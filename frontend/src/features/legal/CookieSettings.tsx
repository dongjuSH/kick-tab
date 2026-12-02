"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { analyticsRefused, privacySignal, setAnalyticsAllowed } from "@/lib/analytics";
import { LegalLink } from "./LegalLink";

/**
 * '쿠키 설정' in the footer (user decision 2026-12-02): statistics are collected by default and
 * any visitor can turn them off for this browser, phones included (privacy policy, article 9).
 * No Figma screen yet (Figma MCP limit): built from the feedback dialog, the signup checkbox and
 * the shared tokens. The ad banners will add their own row here.
 */
export function CookieSettingsButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" className="hover:underline" aria-haspopup="dialog" onClick={() => setOpen(true)}>
        쿠키 설정
      </button>
      {/* Rendered inside the footer's one-line policy list: text wraps again in here. */}
      <Dialog open={open} onClose={() => setOpen(false)} title="쿠키 설정" width={440} className="whitespace-normal">
        {/* Mounted on each open, so it starts from the choice saved now. */}
        <CookieSettingsForm onDone={() => setOpen(false)} />
      </Dialog>
    </>
  );
}

function CookieSettingsForm({ onDone }: { onDone: () => void }) {
  const signal = privacySignal();
  const [allowed, setAllowed] = useState(() => !signal && !analyticsRefused());
  const [failed, setFailed] = useState(false);
  const requiredId = useId();
  const statsId = useId();

  const save = () => {
    // Under GPC nothing is collected whatever is saved, so there is nothing to change.
    if (signal) return onDone();
    if (setAnalyticsAllowed(allowed)) onDone();
    else setFailed(true);
  };

  return (
    <>
      <p className="text-body text-fg-secondary">이 브라우저에서 사용할 쿠키를 고를 수 있습니다.</p>
      <ul className="flex flex-col divide-y divide-line rounded-control border border-line">
        <li className="flex items-start gap-3 p-4">
          <input
            id={requiredId}
            type="checkbox"
            className="mt-[3px] size-4 shrink-0 accent-[var(--kt-text-primary)]"
            checked
            disabled
            aria-describedby={`${requiredId}-desc`}
          />
          <div className="flex flex-col gap-1">
            <label htmlFor={requiredId} className="text-body font-bold text-fg">
              필수 쿠키
            </label>
            <p id={`${requiredId}-desc`} className="text-small text-fg-muted">
              로그인 상태를 유지합니다. 서비스 이용에 필요해 끌 수 없습니다.
            </p>
          </div>
        </li>
        <li className="flex items-start gap-3 p-4">
          <input
            id={statsId}
            type="checkbox"
            className="mt-[3px] size-4 shrink-0 accent-[var(--kt-text-primary)]"
            checked={allowed}
            disabled={signal}
            aria-describedby={`${statsId}-desc`}
            onChange={(event) => {
              setAllowed(event.target.checked);
              setFailed(false);
            }}
          />
          <div className="flex flex-col gap-1">
            <label htmlFor={statsId} className="text-body font-bold text-fg">
              방문 통계 (Google Analytics)
            </label>
            <p id={`${statsId}-desc`} className="text-small text-fg-muted">
              {signal
                ? "브라우저의 추적 거부(GPC) 신호가 켜져 있어 수집하지 않습니다."
                : "많이 보는 화면과 메뉴를 알아 서비스를 개선하는 데 씁니다. 회원 정보는 보내지 않습니다."}
            </p>
          </div>
        </li>
      </ul>
      <p className="text-small text-fg-muted">
        이 브라우저에만 적용되며, 다시 켜면 다음에 여는 화면부터 수집합니다. 자세한 내용은{" "}
        <LegalLink document="privacy" label="개인정보처리방침" className="font-medium text-fg-secondary underline" /> 제9조에
        있습니다.
      </p>
      {failed && (
        <p role="alert" className="rounded-control bg-error-bg p-3 text-label text-error">
          이 브라우저에서는 설정을 저장할 수 없습니다. 브라우저에서 이 사이트의 데이터 저장을 허용한 뒤 다시 시도해 주세요.
        </p>
      )}
      <div className="flex gap-2">
        <Button fullWidth onClick={onDone}>
          취소
        </Button>
        <Button variant="primary" fullWidth onClick={save}>
          저장
        </Button>
      </div>
    </>
  );
}
