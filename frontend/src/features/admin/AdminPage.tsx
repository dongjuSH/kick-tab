"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { notFound, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { Button, ButtonLink } from "@/components/ui/Button";
import { DataState } from "@/components/ui/DataState";
import { loginHref, safeReturnTo } from "@/features/auth/returnTo";
import { checkSession, logout, useAuth } from "@/features/auth/session";
import { MyCard } from "@/features/mypage/MyCard";
import { PasswordDialog } from "@/features/mypage/PasswordDialog";
import { canChangePassword } from "@/features/mypage/model";
import { isApiError } from "@/lib/api/errors";
import { queryKeys } from "@/lib/api/query-keys";
import type { AdminSession, Member } from "@/lib/api/types";
import { AdminCodeCard } from "./AdminCodeCard";
import { AdminReviewList } from "./AdminReviewList";
import { NoticeBox } from "./RemoveReviewDialog";
import { adminSessionQuery } from "./queries";

/**
 * 관리 (Figma 986:22015 · 986:22084, code step 991:22687): the mailed code once per login
 * session (twelve hours), then the hidden reviews and the account. `?returnTo=`: opened from a
 * match whose deletion needed the code again — goes back there after it.
 */
export function AdminPage() {
  const auth = useAuth();
  const isAdmin = auth.status === "member" && auth.member.isAdmin;
  // The session ended while this page was open: say so instead of "not found".
  const [wasAdmin, setWasAdmin] = useState(false);
  if (isAdmin && !wasAdmin) setWasAdmin(true);

  if (auth.status === "loading") {
    return <DataState status="loading" className="rounded-card border border-line bg-surface" />;
  }
  if (auth.status === "guest" && wasAdmin) {
    return (
      <div className="mx-auto flex w-full max-w-[440px] flex-col gap-4 rounded-card border border-line bg-surface p-6">
        <NoticeBox tone="warning" title="로그인이 만료되었습니다">
          <p className="text-body text-fg-secondary">
            다시 로그인하고 인증번호를 확인하면 보던 화면으로 돌아옵니다. 삭제는 처음부터 다시 확인합니다.
          </p>
        </NoticeBox>
        <ButtonLink href={loginHref("/admin")} variant="primary" fullWidth>
          다시 로그인
        </ButtonLink>
      </div>
    );
  }
  if (!isAdmin) notFound();
  return <AdminArea key={auth.member.id} member={auth.member} />;
}

function AdminArea({ member }: { member: Member }) {
  const queryClient = useQueryClient();
  const router = useRouter();
  const back = useSearchParams().get("returnTo");
  const session = useQuery(adminSessionQuery);
  // The list answered that the twelve hours are over.
  const [ended, setEnded] = useState(false);
  // The right was taken away, or the page is switched off: the menu follows the server.
  const gone = isApiError(session.error) && session.error.status === 404;
  useEffect(() => {
    if (gone) void checkSession();
  }, [gone]);

  const setSession = (data: AdminSession) => queryClient.setQueryData(queryKeys.me.adminSession(), data);

  if (gone) notFound();
  if (session.isPending) {
    return <DataState status="loading" className="rounded-card border border-line bg-surface" />;
  }
  if (!session.data) {
    return (
      <DataState
        status="error"
        error={session.error}
        onRetry={() => void session.refetch()}
        errorTitle="관리 페이지를 불러오지 못했습니다"
        className="rounded-card border border-line bg-surface"
      />
    );
  }
  if (session.data.confirmedUntil === null) {
    return (
      <AdminCodeCard
        email={member.email}
        ended={ended || back !== null}
        onConfirmed={(data) => {
          setEnded(false);
          setSession(data);
          if (back) router.replace(safeReturnTo(back));
        }}
      />
    );
  }
  return (
    <div className="flex flex-col kt-section-gap">
      <AdminReviewList
        onConfirmationEnded={() => {
          setEnded(true);
          setSession({ confirmedUntil: null });
        }}
      />
      <AdminAccount member={member} />
    </div>
  );
}

/** 계정 관리 for the operator: the menu has no 마이페이지, so the password is changed here. */
function AdminAccount({ member }: { member: Member }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [notice, setNotice] = useState<{ tone: "done" | "error"; text: string } | null>(null);
  const [leaving, setLeaving] = useState(false);

  const signOut = async () => {
    setLeaving(true);
    setNotice(null);
    if (await logout()) {
      router.push("/");
      return;
    }
    setNotice({ tone: "error", text: "로그아웃하지 못했습니다. 다시 시도해 주세요." });
    setLeaving(false);
  };

  return (
    <div className="flex flex-col gap-3">
      <MyCard title="계정 관리" titleId="admin-account-title">
        <dl className="flex items-center gap-3">
          <dt className="shrink-0 text-label text-fg-muted">이메일</dt>
          <dd className="min-w-0 flex-1 text-body font-medium break-all text-fg">{member.email}</dd>
        </dl>
        <div className="flex flex-col gap-2 lg:flex-row">
          {canChangePassword(member.loginMethod) && (
            <Button
              className="lg:w-[196px]"
              onClick={() => {
                setNotice(null);
                setOpen(true);
              }}
            >
              비밀번호 변경
            </Button>
          )}
          <Button className="lg:w-[196px]" disabled={leaving} onClick={signOut}>
            로그아웃
          </Button>
        </div>
      </MyCard>
      <p role={notice?.tone === "error" ? "alert" : "status"} className={notice?.tone === "error" ? "text-small text-error" : "text-small text-live"}>
        {notice?.text ?? ""}
      </p>
      {canChangePassword(member.loginMethod) && (
        <PasswordDialog
          open={open}
          onClose={() => setOpen(false)}
          onDone={() => {
            setOpen(false);
            setNotice({ tone: "done", text: "비밀번호를 변경했습니다." });
          }}
        />
      )}
    </div>
  );
}
