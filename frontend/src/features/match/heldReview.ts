/**
 * A review the operator has to look at (terms 제8조, user decision 2026-12-15): only its author
 * sees it, marked '검토 중', on the match page and my page (Figma 991:23226 · 991:23741).
 */
export const HELD_SHORT = "다른 이용자에게 보이지 않습니다.";
export const HELD_NOTE = `${HELD_SHORT} 표현을 고쳐 검사를 통과하면 바로 공개됩니다.`;
/** Hidden for someone's rights request (제8조 제8항): another text does not settle it. */
export const HELD_BY_REQUEST = `${HELD_SHORT} 요청을 확인하는 중이라 내용을 고쳐도 운영자가 결정할 때까지 공개되지 않습니다.`;
export const HELD_AFTER_SAVE =
  "평가를 저장했습니다. 운영자 확인이 필요한 표현이 있어 다른 이용자에게는 보이지 않습니다.";
export const HELD_AFTER_EDIT = "수정한 내용도 운영자 확인이 필요해 ‘검토 중’으로 두었습니다.";

/** Under the list for every reader: that something was done, never what (제8조 제8항). */
export function byRequestText(count: number): string {
  return `권리 침해 요청에 따라 조치한 평가가 ${count}건 있습니다.`;
}

export function heldReasonText(reason: string): string {
  return `사유: ${reason}. 잘못 숨겨졌다면 kicktab-auth@gmail.com으로 다시 확인을 요청해 주세요.`;
}
