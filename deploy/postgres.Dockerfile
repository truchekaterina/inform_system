# Собираем только расширение, не переносим компилятор в сервер.
ARG BASE=postgres:15-alpine@sha256:2e7e6344f4d7374d441fadcf75f78025c797f3cc96938d7af60b733f10b43fe4
FROM ${BASE} AS extension
RUN apk add --no-cache git build-base \
 && git clone --depth 1 --branch v0.8.7 https://github.com/pgvector/pgvector.git /vector \
 && cd /vector \
 && test "$(git rev-parse HEAD)" = f37c13f68b57d2c3472b2214fbcff699d6d34876 \
 && make OPTFLAGS="" with_llvm=no \
 && make install with_llvm=no DESTDIR=/output
FROM ${BASE}
COPY --from=extension /output/ /
# Встроенный gosu содержит уязвимую библиотеку Go. Штатные сценарии вызывают его
# только для перехода к postgres. Используем пакет Alpine с тем же синтаксисом.
RUN apk add --no-cache su-exec=0.3-r0 krb5-libs=1.22.5-r0 \
      'busybox>=1.38.0-r13' 'busybox-binsh>=1.38.0-r13' 'ssl_client>=1.38.0-r13' \
 && rm /usr/local/bin/su-exec /usr/local/bin/gosu \
 && sed -i 's/exec gosu postgres /exec su-exec postgres /' /usr/local/bin/docker-entrypoint.sh /usr/local/bin/docker-*.sh \
 && ! grep -q 'exec gosu ' /usr/local/bin/docker-entrypoint.sh /usr/local/bin/docker-*.sh \
 && test "$(su-exec postgres id -u)" = "$(id -u postgres)"
