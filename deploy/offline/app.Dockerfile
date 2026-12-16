FROM vr-ext:15 AS native
COPY build/native /native
WORKDIR /native
RUN apk --repositories-file /dev/null --no-network add /native/apk/*.apk \
 && tar xzf llama.tar.gz --strip-components=1 \
 && cmake -S . -B out -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS_RELEASE="-O2 -DNDEBUG" \
      -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_OPENMP=OFF -DGGML_AVX512=OFF -DGGML_AVX2=OFF -DGGML_AVX=OFF -DGGML_FMA=OFF -DGGML_F16C=OFF \
      -DLLAMA_BUILD_COMMON=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF \
      -DLLAMA_BUILD_SERVER=OFF -DLLAMA_CURL=OFF -DGGML_CCACHE=OFF \
 && cmake --build out --target llama -j 2
COPY source/deploy/offline/generate.cpp /native/
RUN g++ -std=c++17 -O2 -static -s -Iinclude -Iggml/include generate.cpp \
      -Wl,--start-group $(find out -name '*.a') -Wl,--end-group -pthread -o /generate

FROM vr-python:312 AS deps
COPY build/wheels /wheels
COPY source/requirements-runtime.lock /
RUN pip install --no-index --find-links=/wheels --no-deps --only-binary=:all: --target /packages -r /requirements-runtime.lock \
 && PYTHONPATH=/packages pip check
FROM vr-wolf:312
COPY --from=deps /packages /usr/lib/python3.12/site-packages
RUN python -I -c "import ssl, fastapi, httpx, onnxruntime, psycopg, tokenizers"
COPY source/requirements-runtime.lock source/pyproject.toml source/README.md ./
COPY source/src ./src
COPY source/ui ./ui
COPY source/sql ./sql
COPY source/fixtures ./fixtures
COPY source/scripts ./scripts
COPY --from=native /generate /usr/local/bin/vr-generate
ENV ASTRA_OFFLINE=1
USER 10001:10001
EXPOSE 8443
CMD ["python","-m","uvicorn","src.filter.api.app:create_app","--factory","--host","0.0.0.0","--port","8443"]
