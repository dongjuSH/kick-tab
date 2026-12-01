"""Player photos from Commons (chat 01, image stage 3): name matching, license judgement, the
Wikimedia client and the job. No real Wikimedia, Storage or DB is reached."""

from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest

from app.services import player_photos as pp
from app.services.player_photos import (
    Candidate,
    FileCredit,
    PlayerNames,
    Wikimedia,
    WikimediaError,
    judge_file,
    match_player,
    name_matches,
    name_tokens,
    parse_candidates,
    sparql_for,
)


def test_name_tokens_drop_accents_case_and_punctuation():
    assert name_tokens("Mateo Kovačić") == {"mateo", "kovacic"}
    assert name_tokens("Martin Ødegaard") == {"martin", "odegaard"}
    assert name_tokens("O&apos;Reilly") == {"o", "reilly"}
    assert name_tokens(None) == set()


@pytest.mark.parametrize(
    ("player", "label"),
    [
        (PlayerNames("I. Ndiaye", "Iliman Cheikh", "Baroy Ndiaye"), "Iliman Ndiaye"),
        (PlayerNames("Álvaro Fernández", "Álvaro", "Fernández Carreras"), "Álvaro Carreras"),
        (PlayerNames("Bernardo Silva", "Bernardo", "Mota Veiga de Carvalho e Silva"),
         "Bernardo Silva"),
        (PlayerNames("M. Guéhi", "Addji Keaninkin Marc-Israel", "Guéhi"), "Marc Guéhi"),
        (PlayerNames("Rodrygo", "Rodrygo", "Silva de Goes"), "Rodrygo"),
    ],
)
def test_names_that_match(player, label):
    assert name_matches(player, [label])


def test_names_that_do_not_match():
    nunes = PlayerNames("Matheus Nunes", "Matheus Luiz", "Nunes")
    assert not name_matches(nunes, ["Matheus Pereira", "Diego Rosa"])
    assert not name_matches(PlayerNames("S. Lacey", "Shea", "Lacey"), ["Mikita Ramanaŭ"])


def test_only_a_single_namesake_born_that_day_is_matched():
    player = PlayerNames("Daniel", "Daniel", "Sousa")
    one = Candidate("Q1", {"Daniel Sousa"})
    two = Candidate("Q2", {"Daniel Sousa Brito"})
    other = Candidate("Q3", {"Ana García"})
    assert match_player(player, [one, other]) == ("matched", one)
    assert match_player(player, [one, two]) == ("ambiguous", None)
    assert match_player(player, [other]) == ("no_match", None)


def test_among_namesakes_the_only_one_with_a_photo_and_the_full_name_is_taken():
    mbappe = PlayerNames("Kylian Mbappé", "Kylian", "Mbappé Lottin")
    real = Candidate("Q21621995", {"Kylian Mbappé", "Kylian Mbappé Lottin"}, {"Mbappe.jpg"})
    empty = Candidate("Q123410299", {"Kylian Mbappé"})
    assert match_player(mbappe, [empty, real]) == ("matched", real)
    # Two namesakes with photos: we cannot tell which one is our player.
    other = Candidate("Q9", {"Kylian Mbappé"}, {"Other.jpg"})
    assert match_player(mbappe, [real, other]) == ("ambiguous", None)
    # Twins share a surname and a birthday: Tyler's photo is not Jack's.
    jack = PlayerNames("J. Fletcher", "Jack Andrew", "Davidson Fletcher")
    tyler = Candidate("Q137384640", {"Tyler Fletcher", "Tyler Robert Fletcher"}, {"Tyler.jpg"})
    twin = Candidate("Q2", {"Jack Fletcher"})
    assert match_player(jack, [tyler, twin]) == ("ambiguous", None)
    # Without a first name and surname from the provider there is no tie-break.
    assert match_player(PlayerNames("Kylian Mbappé", None, None), [empty, real])[0] == "ambiguous"


def test_sparql_asks_day_precision_footballers_and_parses_files():
    query = sparql_for([date(2000, 3, 6), date(1994, 5, 6), date(2000, 3, 6)])
    assert query.count("xsd:dateTime") == 2
    assert "wikibase:timePrecision 11" in query and "wd:Q937857" in query
    found = parse_candidates({"results": {"bindings": [
        {"p": {"value": "http://www.wikidata.org/entity/Q105956269"},
         "dob": {"value": "2000-03-06T00:00:00Z"}, "name": {"value": "Iliman Ndiaye"},
         "img": {"value": "http://commons.wikimedia.org/wiki/Special:FilePath/"
                          "Iliman%20Ndiaye%20France.jpg"}},
        {"p": {"value": "http://www.wikidata.org/entity/Q105956269"},
         "dob": {"value": "2000-03-06T00:00:00Z"}, "name": {"value": "Iliman Cheikh Ndiaye"}},
    ]}})
    item = found[date(2000, 3, 6)]["Q105956269"]
    assert item.names == {"Iliman Ndiaye", "Iliman Cheikh Ndiaye"}
    assert item.files == {"Iliman Ndiaye France.jpg"}


def page(license_code="cc-by-sa-4.0", credit="Own work", categories=(), **info):
    meta = {
        "License": {"value": license_code},
        "LicenseShortName": {"value": license_code.upper()},
        "LicenseUrl": {"value": "https://creativecommons.org/licenses/by-sa/4.0"},
        "Artist": {"value": '<a href="//commons.wikimedia.org/wiki/User:B">Bryan Berlin</a>'},
        "Credit": {"value": credit},
    }
    return {
        "title": "File:Player.jpg",
        "categories_all": list(categories),
        "imageinfo": [{
            "mime": "image/jpeg", "user": "Berlination", "extmetadata": meta,
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:Player.jpg",
            "thumburl": "https://upload.wikimedia.org/thumb/120px-Player.jpg"
                        "?utm_source=commons.wikimedia.org",
            **info,
        }],
    }


def test_an_own_work_cc_by_sa_photo_is_used_with_its_full_credit():
    credit = judge_file(page())
    assert isinstance(credit, FileCredit)
    assert (credit.license_name, credit.license_version) == ("CC BY-SA", "4.0")
    assert credit.author == "Bryan Berlin" and credit.uploader == "Berlination"
    assert credit.thumb_url == "https://upload.wikimedia.org/thumb/120px-Player.jpg"
    assert credit.source_page.endswith("File:Player.jpg")
    assert judge_file(page("cc-by-3.0-de")).license_name == "CC BY"  # ported version
    cc0 = page("cc0")
    cc0["imageinfo"][0]["extmetadata"]["LicenseUrl"] = {"value": ""}
    assert judge_file(cc0).license_url == pp.CC0_URL


@pytest.mark.parametrize(
    ("changed", "reason"),
    [
        ({"license_code": "pd"}, "license not allowed"),
        ({"license_code": "cc-by-nc-sa-4.0"}, "license not allowed"),
        ({"license_code": "cc-by-nd-4.0"}, "license not allowed"),
        ({"credit": "https://www.flickr.com/photos/x/1"}, "outside source"),
        ({"credit": "YouTube", "categories": ["Category:Flickr review needed"]}, "doubt"),
        ({"categories": ["Category:Deletion requests December 2026"]}, "doubt"),
        ({"mime": "image/svg+xml"}, "not a photo"),
        ({"thumburl": "https://evil.example/x.jpg"}, "no thumbnail"),
    ],
)
def test_files_we_may_not_show(changed, reason):
    assert reason in judge_file(page(**changed))


def test_an_outside_source_needs_a_passed_review_and_an_author():
    reviewed = page(credit="YouTube", categories=[
        "Category:Files from external sources with reviewed licenses"])
    assert isinstance(judge_file(reviewed), FileCredit)
    vrts = page(credit="https://www.soccer.ru/galery/1", categories=[
        "Category:Items with VRTS permission confirmed"],
        thumburl="https://thumb.wikimedia.org/wikipedia/commons/thumb/1/17/K.jpg/120px-K.jpg")
    assert judge_file(vrts).thumb_url.startswith("https://thumb.wikimedia.org/")
    no_author = page()
    no_author["imageinfo"][0]["extmetadata"]["Artist"] = {"value": " "}
    assert judge_file(no_author) == "no author"
    non_free = page()
    non_free["imageinfo"][0]["extmetadata"]["NonFree"] = {"value": "true"}
    assert judge_file(non_free) == "non-free"


def test_commons_client_follows_continuation_and_names_itself():
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        assert request.headers["user-agent"] == "KickTab (https://kicktab.app)"
        if "clcontinue" not in request.url.params:
            return httpx.Response(200, json={
                "continue": {"clcontinue": "1|x", "continue": "||"},
                "query": {"normalized": [{"from": "File:A_b.jpg", "to": "File:A b.jpg"}],
                          "pages": [{"title": "File:A b.jpg", "imageinfo": [{"mime": "x"}],
                                     "categories": [{"title": "Category:One"}]}]}})
        # A continued answer may carry an older revision; the first one is kept.
        return httpx.Response(200, json={"query": {"pages": [
            {"title": "File:A b.jpg", "imageinfo": [{"mime": "old"}],
             "categories": [{"title": "Category:Two"}]}]}})

    wiki = Wikimedia(transport=httpx.MockTransport(handler))
    pages = wiki.files(["A_b.jpg"])
    assert pages["A_b.jpg"]["categories_all"] == ["Category:One", "Category:Two"]
    assert pages["A_b.jpg"]["imageinfo"] == [{"mime": "x"}]
    assert calls[0].url.params["iiurlwidth"] == "120" and wiki.requests == 2


def test_wikimedia_refusals_stop_without_retrying():
    wiki = Wikimedia(transport=httpx.MockTransport(lambda r: httpx.Response(429)))
    with pytest.raises(WikimediaError, match="HTTP 429"):
        wiki.candidates([date(2000, 1, 1)])
    with pytest.raises(WikimediaError):
        wiki.thumbnail("https://evil.example/x.jpg")
    assert wiki.requests == 1


def test_job_matches_checks_licenses_and_keeps_one_photo(monkeypatch):
    from app.sync import player_photos as job
    from app.sync.registry import JobContext

    ndiaye = SimpleNamespace(id=18592, name="I. Ndiaye", firstname="Iliman", lastname="Ndiaye",
                             birth_date=date(2000, 3, 6))
    nunes = SimpleNamespace(id=41621, name="Matheus Nunes", firstname="Matheus",
                            lastname="Nunes", birth_date=date(1998, 8, 27))
    lacey = SimpleNamespace(id=557462, name="S. Lacey", firstname="Shea", lastname="Lacey",
                            birth_date=date(2007, 4, 14))
    unknown = SimpleNamespace(id=1, name="X. Nobody", firstname="X", lastname="Nobody",
                              birth_date=date(2000, 3, 6))
    monkeypatch.setattr(job, "_targets", lambda *a: [ndiaye, nunes, lacey, unknown])
    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    records: list[tuple] = []
    monkeypatch.setattr(job, "_record", lambda s, pid, status, now, **kw: records.append(
        (pid, status, kw.get("qid"), kw["credit"].file if kw.get("credit") else None)))
    saved: list[tuple] = []
    monkeypatch.setattr(job, "save_asset", lambda session, storage, **kw: saved.append(
        (kw["kind"], kw["subject"], kw["content_type"])))
    monkeypatch.setattr(job, "ImageStorage", lambda: SimpleNamespace(
        ensure_bucket=lambda: False, close=lambda: None))

    class FakeWiki:
        requests = 3

        def candidates(self, dates):
            return {
                date(2000, 3, 6): {"Q1": Candidate("Q1", {"Iliman Ndiaye"}, {"Ndiaye.jpg"})},
                date(1998, 8, 27): {"Q2": Candidate("Q2", {"Matheus Nunes"}, {"Nunes.jpg"})},
                date(2007, 4, 14): {"Q3": Candidate("Q3", {"Shea Lacey"})},
            }

        def files(self, names):
            good, bad = page(), page("cc-by-nc-4.0")
            good["title"], bad["title"] = "File:Ndiaye.jpg", "File:Nunes.jpg"
            return {"Ndiaye.jpg": good, "Nunes.jpg": bad}

        def thumbnail(self, url):
            return b"jpeg", "image/jpeg"

        def close(self):
            pass

    monkeypatch.setattr(job, "Wikimedia", FakeWiki)
    monkeypatch.setattr(job, "_collect_names", lambda *a: 0)  # tested on its own below
    session = SimpleNamespace(commit=lambda: None)
    ctx = JobContext(session=session, params={})
    job.sync_player_photos(ctx)

    assert sorted(records) == [
        (1, "no_match", None, None),
        (18592, "matched", "Q1", "Ndiaye.jpg"),
        (41621, "no_photo", "Q2", None),  # non-commercial license refused
        (557462, "no_photo", "Q3", None),  # no image on Wikidata
    ]
    assert saved == [("player_photo", "18592", "image/jpeg")]
    assert ctx.other_api_requests == 3


def test_author_signatures_are_trimmed():
    assert pp.author_text('<a href="x">Steindy</a> (<a href="y">talk</a>) 19:34, 2 June 2013 '
                          "(UTC)") == "Steindy"
    assert pp.author_text("Jeollo von VfB-exklusiv.de") == "Jeollo von VfB-exklusiv.de"
    assert pp.author_text("User:Zafer") == "Zafer"


def test_commons_batches_never_name_more_than_fifty_files():
    from app.sync.player_photos import _file_batches

    matched = [(i, Candidate(f"Q{i}", files={f"{i}-{n}.jpg" for n in range(i % 15)}))
               for i in range(200)]
    batches = _file_batches(matched)
    assert [p for batch in batches for p in batch] == matched
    assert all(sum(min(len(c.files), 10) for _, c in batch) <= 50 for batch in batches)


def test_korean_names_come_from_label_aliases_and_redirects():
    found = pp.parse_names({"results": {"bindings": [
        {"p": {"value": "http://www.wikidata.org/entity/Q28967995"},
         "label": {"value": "엘링 홀란"}, "alias": {"value": "엘링 홀란드"},
         "en": {"value": "Erling Haaland"}, "enAlias": {"value": "Erling Braut Haaland"},
         "article": {"value": "https://ko.wikipedia.org/wiki/%EC%97%98%EB%A7%81_%ED%99%80%EB%9E%80"}},
        {"p": {"value": "http://www.wikidata.org/entity/Q1"}},
    ]}})
    item = found["Q28967995"]
    assert item.label == "엘링 홀란" and item.article == "엘링 홀란"
    # English full names too: API-Football gives "E. Haaland".
    assert item.names == {"엘링 홀란", "엘링 홀란드", "Erling Haaland", "Erling Braut Haaland"}
    assert found["Q1"].names == set() and found["Q1"].label is None
    assert pp.clean_alias("김민재 (1996년생 축구 선수)") == "김민재"
    assert "wikibase" not in pp.names_sparql(["Q2", "Q1"]) and "wd:Q1 wd:Q2" in pp.names_sparql(
        ["Q2", "Q1"])


def test_redirects_follow_continuation():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "ko.wikipedia.org"
        if "rdcontinue" not in request.url.params:
            first = {"title": "엘링 홀란", "redirects": [{"title": "엘링 할란드"}]}
            return httpx.Response(200, json={"continue": {"rdcontinue": "1", "continue": "||"},
                                             "query": {"pages": [first]}})
        return httpx.Response(200, json={"query": {"pages": [
            {"title": "엘링 홀란", "redirects": [{"title": "엘링 홀란드"}]}]}})

    wiki = Wikimedia(transport=httpx.MockTransport(handler))
    assert wiki.redirects(["엘링 홀란"]) == {"엘링 홀란": ["엘링 할란드", "엘링 홀란드"]}
    assert wiki.requests == 2


def test_names_step_stores_one_row_per_spelling_and_marks_the_label(monkeypatch):
    from app.sync import player_photos as job

    executed: list = []

    class Session:
        def execute(self, statement):
            executed.append(statement)
            if "FROM player_photos" in str(statement) and "SELECT" in str(statement):
                return [(1100, "Q28967995"), (1101, "Q28967995"), (7, "Q7")]
            return None

        def commit(self):
            pass

    class FakeWiki:
        def item_names(self, qids):
            names = {"엘링 홀란", "엘링 홀란드"}
            return {"Q28967995": pp.ItemNames("엘링 홀란", names, "엘링 홀란")}

        def redirects(self, titles):
            assert titles == ["엘링 홀란"]
            return {"엘링 홀란": ["엘링 할란드", "엘링홀란 (축구)"]}

    monkeypatch.setattr(job.time, "sleep", lambda _: None)
    stored: list[tuple] = []
    monkeypatch.setattr(job, "_store_names", lambda s, pid, names: stored.append(
        (pid, names.label, sorted(names.names))))
    assert job._collect_names(Session(), FakeWiki(), datetime(2026, 12, 1, tzinfo=UTC), {}) == 3
    spellings = ["엘링 할란드", "엘링 홀란", "엘링 홀란드", "엘링홀란 (축구)"]
    assert stored[0] == (1100, "엘링 홀란", spellings)
    assert stored[1][0] == 1101 and stored[2] == (7, None, [])
    assert any(str(s).startswith("UPDATE player_photos") for s in executed)


def test_store_names_dedupes_spellings_and_keeps_the_label():
    from app.sync import player_photos as job

    executed: list = []
    session = SimpleNamespace(execute=lambda st: executed.append(st))
    job._store_names(session, 1100, pp.ItemNames(
        "엘링 홀란", {"엘링 홀란", "엘링홀란", "엘링 할란드", "엘링 홀란 (축구)"}))
    rows = executed[1].compile().params
    values = sorted((v for k, v in rows.items() if k.startswith("alias")), key=str)
    labels = [v for k, v in rows.items() if k.startswith("is_label")]
    assert values == ["엘링 할란드", "엘링 홀란"] and sorted(labels) == [False, True]


@pytest.mark.parametrize("artist", ["Unknown author", "unknown", "Anonymous", "N/A", "작자 미상"])
def test_an_unknown_author_cannot_be_credited(artist):
    file = page()
    file["imageinfo"][0]["extmetadata"]["Artist"] = {"value": artist}
    assert judge_file(file) == "no author"
    file["imageinfo"][0]["extmetadata"]["Artist"] = {"value": "Nathan Smith"}
    assert isinstance(judge_file(file), FileCredit)


def test_unreviewed_is_not_a_review_and_the_source_page_is_required():
    unreviewed = page(credit="https://www.flickr.com/photos/x/1",
                      categories=["Category:Unreviewed files from Flickr"])
    assert "doubt" in judge_file(unreviewed)
    vague = page(credit="https://www.flickr.com/photos/x/1",
                 categories=["Category:Files reviewed elsewhere"])
    assert "outside source" in judge_file(vague)
    passed = page(credit="https://www.flickr.com/photos/x/1",
                  categories=["Category:Flickr images reviewed by FlickreviewR 2"])
    assert isinstance(judge_file(passed), FileCredit)
    no_page = page()
    no_page["imageinfo"][0]["descriptionurl"] = ""
    assert judge_file(no_page) == "no source page"
    elsewhere = page()
    elsewhere["imageinfo"][0]["descriptionurl"] = "https://evil.example/File:Player.jpg"
    assert judge_file(elsewhere) == "no source page"


def test_a_lone_namesake_must_carry_the_players_own_name():
    jack = PlayerNames("J. Fletcher", "Jack Andrew", "Davidson Fletcher")
    tyler = Candidate("Q137384640", {"Tyler Fletcher", "Tyler Robert Fletcher"}, {"T.jpg"})
    assert match_player(jack, [tyler]) == ("no_match", None)  # only Tyler was found
    jack_item = Candidate("Q1", {"Jack Fletcher"}, {"J.jpg"})
    assert match_player(jack, [jack_item]) == ("matched", jack_item)
    # A shown name with no initial, a mononym and a surname-only provider name still match.
    koke = PlayerNames("Koke", "Jorge", "Resurrección Merodio")
    assert match_player(koke, [Candidate("Q2", {"Koke"})])[0] == "matched"
    no_first = PlayerNames("E. Haaland", None, None)
    assert match_player(no_first, [Candidate("Q3", {"Erling Haaland"})])[0] == "matched"
    assert match_player(no_first, [Candidate("Q4", {"Astrid Haaland"})])[0] == "no_match"


def test_negative_wording_is_never_taken_as_own_work_or_a_review():
    # Codex 지적 N1 (2차): words inside a negative phrase are not a pass.
    not_own = page(credit="Not own work. Source: https://www.flickr.com/photos/x/1")
    assert "outside source" in judge_file(not_own)
    not_reviewed = page(credit="https://www.flickr.com/photos/x/1",
                        categories=["Category:Files not reviewed by a license reviewer"])
    assert "doubt" in judge_file(not_reviewed)
    own = page(credit="Own work, cropped by the uploader")
    assert isinstance(judge_file(own), FileCredit)
