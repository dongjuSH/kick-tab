/* Kakao / Google sign-in on the screen (docs/social-login-plan.md §3), on the real modules. */
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";
import { test } from "node:test";
import ts from "typescript";

const src = fileURLToPath(new URL("../src", import.meta.url));
const read = (file) => fs.readFileSync(path.join(src, file), "utf8");
function load(request) {
  const code = ts.transpileModule(read(`${request}.ts`), {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const loaded = { exports: {} };
  vm.runInNewContext(`(function(module,exports){${code}\n})`, { URL, URLSearchParams })(loaded, loaded.exports);
  return loaded.exports;
}

const { socialError, socialStartHref, withoutError } = load("features/auth/social");
const { safeReturnTo } = load("features/auth/returnTo");
const { socialSignupStatus, signupStatus } = load("features/auth/rules");

test("every reason the server sends has its notice, anything else shows nothing", () => {
  const server = fs.readFileSync(path.join(src, "../../backend/app/api/routes/social.py"), "utf8") +
    fs.readFileSync(path.join(src, "../../backend/app/services/social.py"), "utf8");
  for (const reason of ["refused", "no_email", "cancelled", "provider", "expired", "withdrawing"]) {
    assert.match(server, new RegExp(`"${reason}"`), reason);
    assert.ok(socialError(reason)?.text, reason);
  }
  assert.equal(
    socialError("refused").text,
    "이 방식으로 계속할 수 없습니다. 이전에 사용한 로그인 방법을 선택해 주세요.",
  );
  assert.equal(socialError("withdrawing").text, "탈퇴를 처리하고 있습니다. 완료되면 계정 정보가 삭제됩니다.");
  for (const other of [null, "", "x", "toString", "__proto__"]) assert.equal(socialError(other), null);
});

test("the buttons carry returnTo and the signup link drops an old error", () => {
  assert.equal(
    socialStartHref("kakao", "/matches/5?tab=reviews"),
    "/api/v1/auth/kakao/start?returnTo=%2Fmatches%2F5%3Ftab%3Dreviews",
  );
  assert.equal(
    withoutError("returnTo=%2Fmatches%2F5&intent=review%3A5&error=refused"),
    "?returnTo=%2Fmatches%2F5&intent=review%3A5",
  );
  assert.equal(withoutError("error=expired"), "");
  assert.equal(safeReturnTo("/signup/social"), "/");
});

test("the social signup asks for a code only when needed, then nickname and confirmations", () => {
  const all = { termsOfService: true, privacyCollection: true, age14OrOlder: true };
  const status = (codeReady, nickname, confirmations) => socialSignupStatus({ codeReady, nickname, confirmations });
  assert.equal(status(false, "축구회원", all).message, "이메일 인증번호를 받아 입력해 주세요.");
  assert.equal(status(true, "가", all).ready, false);
  for (const key of Object.keys(all)) assert.equal(status(true, "축구회원", { ...all, [key]: false }).ready, false, key);
  assert.equal(status(true, "축구회원", all).ready, true);
  const email = { verified: true, nickname: "축구회원", password: "abcd1234", passwordConfirm: "abcd1234" };
  assert.equal(signupStatus({ ...email, confirmations: all }).ready, true);
});

test("the buttons follow the switch, keep the review intent and the providers' looks", () => {
  const buttons = read("features/auth/SocialButtons.tsx");
  assert.match(buttons, /if \(!options\.data\?\.enabled\) return null;/);
  assert.match(buttons, /if \(intent !== null\) rememberReviewIntent\(intent\)/);
  for (const part of ["#FEE500", "#000000", "/brand/google-g.png", "rgb(0_0_0/0.85)", "카카오 로그인", "#747775", "#1F1F1F", "bg-white",
    "Google로 계속하기", 'weight: "500"', 'document="privacy"']) assert.ok(buttons.includes(part), part);
  assert.doesNotMatch(read("features/auth/AuthForm.tsx"), /준비 중/);
  assert.match(read("features/auth/SignupForm.tsx"), /!verified && !codeSent && <SocialButtons/);
});

test("the signup form names the sign-up it was opened for", () => {
  const form = read("features/auth/SocialSignupForm.tsx");
  assert.equal(form.match(/signupId: signup\.signupId/g)?.length, 2);
});

test("a withdrawal Kakao has not finished says so on the login page", () => {
  const dialog = read("features/mypage/WithdrawDialog.tsx");
  assert.match(dialog, /waiting \? "\/login\?error=withdrawing" : "\/"/);
  assert.match(dialog, /타사 연결/);
});
