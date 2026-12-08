-- 0005에서 바뀐 overseas_lab_revisions 칸의 코멘트를 모델(Base.metadata)의 글자와 같게 맞춘다(모델의 comment=가 원본).

COMMENT ON COLUMN overseas_lab_revisions.lab_name IS '그 시점의 연구소명(예 "SARC+ACL"). 파트가 나뉜 연구소는 파트 전부에 같은 값';
COMMENT ON COLUMN overseas_lab_revisions.name IS '그 시점의 파트명(예 "CPU" · "GPU (ACL)"). 파트가 없는 연구소는 연구소명과 같다';
