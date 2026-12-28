# python:3.14-slim, pinned by digest. Dependabot proposes updates.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# The program has no dependencies: drop pip and friends, which only add things to patch.
RUN rm -rf /usr/local/lib/python3.14/site-packages/* /usr/local/bin/pip* \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY timemachine/ timemachine/
USER 10001:10001
ENTRYPOINT ["python", "-B", "-m", "timemachine", "--data", "/data"]
CMD ["--help"]
