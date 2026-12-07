-- 0004에서 칸이 바뀐 두 테이블(overseas_labs · overseas_lab_revisions)의 코멘트를 모델(Base.metadata)의 글자와 같게 맞춘다(모델의 comment=가 원본).

COMMENT ON TABLE overseas_labs IS '해외연구소·파트 식별 정보(SARC는 CPU·GPU·TOTAL로 분리). 이름 · 통화 등 속성은 overseas_lab_revisions에 달마다 있다.';
COMMENT ON COLUMN overseas_labs.id IS NULL;
COMMENT ON COLUMN overseas_labs.pk IS '연구소 식별 키 ("SARC:CPU", "DSRA", ...). cost_entries 등의 scope_key로 쓰인다';
COMMENT ON COLUMN overseas_labs.lab_code IS '연구소 코드 ("SARC"). 워크북 1개 = lab_code 1개 — 프론트 탭은 이 값으로 묶는다';
COMMENT ON COLUMN overseas_labs.part_code IS '파트 코드 ("CPU" | "GPU" | "TOTAL"), 없으면 NULL';
COMMENT ON COLUMN overseas_labs.created_at IS '최초 입력 시각';
COMMENT ON COLUMN overseas_labs.updated_at IS '마지막 갱신 시각';

COMMENT ON TABLE overseas_lab_revisions IS '연구소·파트 속성(이름·국가·통화·사용여부·순서·메모·삭제)의 월별 값 — 속성은 이 테이블에만 있다. 어떤 달을 볼 때 yyyymm이 그 달 이하인 가장 최근 행의 값을 쓰고, 그런 행이 없으면 그 달에는 없던 연구소다.';
COMMENT ON COLUMN overseas_lab_revisions.id IS NULL;
COMMENT ON COLUMN overseas_lab_revisions.lab_pk IS '연구소·파트 식별 키(overseas_labs.pk — 파트까지, 예 "SARC:CPU")';
COMMENT ON COLUMN overseas_lab_revisions.yyyymm IS '이 값이 적용되기 시작하는 편성 기준연월 YYYYMM 정수. 0 = 처음부터(이력이 생기기 전부터 쓰던 값)';
COMMENT ON COLUMN overseas_lab_revisions.name IS '그 시점의 연구소명(파트가 있으면 파트 이름까지, 예 "SARC+ACL · CPU")';
COMMENT ON COLUMN overseas_lab_revisions.country IS '그 시점의 소재 국가';
COMMENT ON COLUMN overseas_lab_revisions.currency IS '그 시점의 현지통화';
COMMENT ON COLUMN overseas_lab_revisions.is_active IS '그 시점의 사용 여부. false면 취합·집계표·증감분석에서 숨기지만 데이터는 보존';
COMMENT ON COLUMN overseas_lab_revisions.sort_order IS '그 시점의 표시 순서(lab_code 단위, 같은 lab_code의 파트들은 같은 값)';
COMMENT ON COLUMN overseas_lab_revisions.memo IS '그 시점의 메모(계산에 쓰이지 않음)';
COMMENT ON COLUMN overseas_lab_revisions.is_deleted IS '그 시점에 삭제된 연구소인가';
COMMENT ON COLUMN overseas_lab_revisions.created_at IS '이 이력이 기록된 시각';
COMMENT ON COLUMN overseas_lab_revisions.updated_at IS '마지막 갱신 시각';
