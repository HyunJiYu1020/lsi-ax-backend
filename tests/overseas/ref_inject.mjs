// VM 하네스용 — 서버 없이 돌리는 core.js에 기준정보(연구소 · 비용계정)를 꽂는다.
//
// core.js는 이 둘을 코드에 들고 있지 않다(2026-11-25에 걷어냈다): 연구소는 /overseas/labs,
// 비용계정은 공통코드(OVERSEAS_CATEGORY)에서 받는다. 브라우저 하네스(screens_harness ·
// upload_grid_harness)는 실제 서버에 붙으니 그냥 되지만, vm으로 돌리는 하네스는 fetch가
// stub이라 아무것도 안 들어온다 — 안 꽂으면 연구소 탭도 계정 행도 빈 채로 돌아서, 업로드
// 파싱이 "계정 목록에 없는 행"만 내놓고 수식 대조는 전부 빈 맵이 된다(틀린 게 아니라 빈 것이라
// 테스트 메시지만 봐서는 원인을 못 찾는다 — 그래서 여기 적어 둔다).
//
// 꽂는 순서가 뜻이다: 계층 표(OV_CAT_PARENT)를 먼저 세워야 ovCatsApply가 들여쓰기를 셀 수 있고
// (core.js의 공통코드 fetch 콜백과 같은 순서다), 연구소는 ovSyncLabs가 OV_LABS · OV_TBL_ORDER ·
// OV_ALLPK 셋을 한꺼번에 맞춘다(하나만 바꾸면 없는 연구소를 찾다가 터진다).
import { LABS, CATS, SHEETS, LAB_SHEETS } from './ref_fixture.mjs';

export function refEpilogue(labs) {
  return `
;var __refCats = ${JSON.stringify(CATS)}, __refLabs = ${JSON.stringify(labs || LABS)},
    __refSheets = ${JSON.stringify(SHEETS)}, __refLabSheets = ${JSON.stringify(LAB_SHEETS)};
// ovEnsure()가 S.ov를 새로 세우면(ovSeed) 연구소 목록이 비므로, 하네스가 그 뒤에 다시 부른다.
function ovRefApply() {
  OV_CAT_PARENT = {}; OV_CAT_HAS_CHILD = new Set();
  __refCats.forEach(function (r) {
    OV_CAT_PARENT[r.code] = r.parent_code || null;
    if (r.parent_code) OV_CAT_HAS_CHILD.add(r.parent_code);
  });
  ovCatsApply(__refCats);
  ovSheetsApply(__refSheets);
  ovLabSheetsApply(__refLabSheets);
  S.ov = S.ov || {};
  S.ov.labs = ovLabsFromApi(__refLabs);
  ovSyncLabs();
}
ovRefApply();
`;
}

// S.ov를 하네스가 통째로 다시 세우는 경우(js_upload_harness) 쓸 연구소 목록 — 화면이 쓰는 모양
// ({c, n, parts, ...})으로 접어서 준다. S.ov.labs를 빼고 세우면 ovEnsure가 빈 목록으로 되돌린다.
export { LABS, CATS, SHEETS, LAB_SHEETS };
