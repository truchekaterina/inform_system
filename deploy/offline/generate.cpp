// One process per admitted turn. No model hub, HTTP server or prompt arguments.
#include "llama.h"
#include <chrono>
#include <iostream>
#include <iterator>
#include <string>
#include <vector>

int main() {
    std::string prompt(std::istreambuf_iterator<char>(std::cin), {});
    if (prompt.empty() || prompt.size() > 16384) return 1;
    using clock = std::chrono::steady_clock;
    const auto start = clock::now();
    llama_backend_init();
    auto params = llama_model_default_params();
    params.n_gpu_layers = 0;
    // Read weights once instead of repeatedly faulting mapped pages under memory pressure.
    params.use_mmap = false;
    auto model = llama_model_load_from_file("/app/models/qwen/qwen2.5-0.5b-instruct-q4_k_m.gguf", params);
    if (!model) return 2;
    auto vocab = llama_model_get_vocab(model);
    std::vector<llama_token> ids(960);
    int n = llama_tokenize(vocab, prompt.data(), prompt.size(), ids.data(), ids.size(), false, true);
    if (n <= 0) return 3;
    auto cfg = llama_context_default_params();
    cfg.n_ctx = 1024;
    cfg.n_batch = 1024;
    cfg.n_ubatch = 128;
    cfg.n_threads = cfg.n_threads_batch = 2;
    auto ctx = llama_init_from_model(model, cfg);
    if (!ctx) return 4;
    const auto ready = clock::now();
    std::cerr << "load time ms " << std::chrono::duration_cast<std::chrono::milliseconds>(ready-start).count() << '\n';
    auto sampler = llama_sampler_init_greedy();
    auto batch = llama_batch_get_one(ids.data(), n);
    llama_token token;
    for (int i = 0; i < 64; ++i) {
        if (llama_decode(ctx, batch)) return 5;
        token = llama_sampler_sample(sampler, ctx, -1);
        if (llama_vocab_is_eog(vocab, token)) break;
        char buf[512];
        int len = llama_token_to_piece(vocab, token, buf, sizeof(buf), 0, false);
        if (len < 0) return 6;
        std::cout.write(buf, len);
        batch = llama_batch_get_one(&token, 1);
    }
    llama_sampler_free(sampler);
    llama_free(ctx);
    llama_model_free(model);
    llama_backend_free();
}
