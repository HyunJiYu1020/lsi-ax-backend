-- 0007에서 바뀐 테이블 코멘트를 모델(Base.metadata)의 글자와 같게 맞춘다(모델의 comment=가 원본).

COMMENT ON TABLE overseas_lab_revisions IS '연구소·파트 속성(이름·통화·사용여부·순서·메모·삭제)의 월별 값 — 속성은 이 테이블에만 있다. 어떤 달을 볼 때 yyyymm이 그 달 이하인 가장 최근 행의 값을 쓰고, 그런 행이 없으면 그 달에는 없던 연구소다.';
