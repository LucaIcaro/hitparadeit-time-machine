# python:3.14-slim, pinned by digest. Dependabot proposes updates.
FROM python:3.14-slim@sha256:f184ac0582d6fbb935f7398493e0e2dc0a378afb0ee0ce9fe9cf42529e419f76

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# The program has no dependencies: drop pip and friends, which only add things to patch.
RUN rm -rf /usr/local/lib/python3.14/site-packages/* /usr/local/bin/pip* \
 && useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY timemachine/ timemachine/
USER 10001:10001
ENTRYPOINT ["python", "-B", "-m", "timemachine", "--data", "/data"]
CMD ["--help"]
