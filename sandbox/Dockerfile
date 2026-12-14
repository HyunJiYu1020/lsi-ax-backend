# 가공용 코드 실행 이미지(app/shared/core/sandbox.py의 container · QUERY.md 9절).
# 모델이 쓴 파이썬이 이 안에서 돈다 — 서버 코드 · 접속 정보는 넣지 않는다.
#
#   docker build -t slsi-sandbox:1 sandbox/
#   .env: SANDBOX_BACKEND=container / SANDBOX_IMAGE=slsi-sandbox:1
FROM python:3.12-slim

# 그림 · PDF에 한글이 깨지지 않게 한글 글꼴을 넣는다.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-nanum && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY matplotlibrc /etc/matplotlibrc
ENV MATPLOTLIBRC=/etc/matplotlibrc MPLBACKEND=Agg PYTHONDONTWRITEBYTECODE=1

USER 65534:65534
WORKDIR /work/out
