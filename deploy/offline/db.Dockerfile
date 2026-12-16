FROM vr-ext:15 AS compiler
WORKDIR /vector
RUN test "$(git rev-parse HEAD)" = f37c13f68b57d2c3472b2214fbcff699d6d34876 \
 && git diff --exit-code HEAD && make clean && make OPTFLAGS="" with_llvm=no \
 && make install with_llvm=no DESTDIR=/rebuilt
FROM vr-pg:15
COPY --from=compiler /rebuilt/ /
