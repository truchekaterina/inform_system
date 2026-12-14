# Собираем только расширение, не переносим компилятор в сервер.
ARG BASE=postgres:15-alpine@sha256:d8b7ec839863b06e7767043b78fe457abac4a467d515669f33db72fa6a232f0d
FROM ${BASE} AS extension
RUN apk add --no-cache git build-base \
 && git clone --depth 1 --branch v0.8.7 https://github.com/pgvector/pgvector.git /vector \
 && cd /vector \
 && test "$(git rev-parse HEAD)" = f37c13f68b57d2c3472b2214fbcff699d6d34876 \
 && make OPTFLAGS="" with_llvm=no \
 && make install with_llvm=no DESTDIR=/output
FROM ${BASE}
COPY --from=extension /output/ /
# Встроенный gosu содержит уязвимую библиотеку Go. Штатный entrypoint вызывает его
# только для перехода к postgres. Используем пакет Alpine с тем же синтаксисом.
RUN apk add --no-cache su-exec=0.3-r0 \
 && rm /usr/local/bin/su-exec /usr/local/bin/gosu \
 && sed -i 's/exec gosu postgres /exec su-exec postgres /' /usr/local/bin/docker-entrypoint.sh \
 && test "$(su-exec postgres id -u)" = "$(id -u postgres)"
