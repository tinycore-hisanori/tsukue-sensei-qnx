// stt: speech-to-text for tsukue-sensei on QNX (whisper.cpp).
//   stt -m MODEL -f FILE.raw            transcribe one 16 kHz / 16-bit / mono raw PCM file
//   stt -m MODEL -s                     server: read "path[<TAB>prompt words]" per line on stdin,
//                                       print one line of text per file (model stays loaded)
//   options: -l LANG (default ja)  -t THREADS (default 4)  -p "initial prompt"
//            -c N  encoder context (default: fit to the audio; 1500 = full 30 s)
#include "whisper.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <chrono>

static bool read_pcm(const char *path, std::vector<float> &out)
{
    FILE *f = fopen(path, "rb");
    if (!f) return false;
    out.clear();
    int16_t buf[4096];
    size_t n;
    while ((n = fread(buf, 2, 4096, f)) > 0)
        for (size_t i = 0; i < n; i++) out.push_back(buf[i] / 32768.0f);
    fclose(f);
    return true;
}

static int g_ctx = -1;   // -c: encoder context; -1 = fit to the audio length (50 per second)

static std::string transcribe(whisper_context *ctx, const std::vector<float> &pcm, const char *lang, int threads, const char *prompt)
{
    whisper_full_params p = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    // Whisper always encodes a 30 s window. For a short question, shrinking the window
    // to the real length (+ margin) makes the encoder several times faster.
    int ac = g_ctx;
    if (ac < 0) { ac = (int)(pcm.size() / 16000.0 * 50) + 64; if (ac > 1500) ac = 1500; }
    p.audio_ctx = ac;
    p.language = lang;
    p.n_threads = threads;
    p.translate = false;
    p.no_timestamps = true;
    p.print_progress = false;
    p.print_realtime = false;
    p.print_special = false;
    p.print_timestamps = false;
    p.suppress_blank = true;
    p.temperature_inc = 0.0f;        // no slow re-decoding at higher temperatures: one pass, always
    p.single_segment = true;         // a question is one short utterance
    // stop runaway repetition: about 12 tokens per second of speech is plenty for Japanese
    p.max_tokens = (int)(pcm.size() / 16000.0 * 12) + 8;
    if (prompt && *prompt) p.initial_prompt = prompt;
    if (whisper_full(ctx, p, pcm.data(), (int)pcm.size()) != 0) return "";
    std::string text;
    for (int i = 0; i < whisper_full_n_segments(ctx); i++) text += whisper_full_get_segment_text(ctx, i);
    return text;
}

static void quiet_log(enum ggml_log_level, const char *, void *) {}

int main(int argc, char **argv)
{
    const char *model = nullptr, *file = nullptr, *lang = "ja", *prompt = nullptr;
    int threads = 4;
    bool server = false, verbose = false;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        if (a == "-m" && i + 1 < argc) model = argv[++i];
        else if (a == "-f" && i + 1 < argc) file = argv[++i];
        else if (a == "-l" && i + 1 < argc) lang = argv[++i];
        else if (a == "-t" && i + 1 < argc) threads = atoi(argv[++i]);
        else if (a == "-p" && i + 1 < argc) prompt = argv[++i];
        else if (a == "-s") server = true;
        else if (a == "-v") verbose = true;
        else if (a == "-c" && i + 1 < argc) g_ctx = atoi(argv[++i]);
    }
    if (!model || (!file && !server)) {
        fprintf(stderr, "usage: stt -m MODEL (-f FILE.raw | -s) [-l ja] [-t 4] [-p prompt]\n");
        return 1;
    }
    if (!verbose) whisper_log_set(quiet_log, nullptr);
    auto t0 = std::chrono::steady_clock::now();
    whisper_context_params cp = whisper_context_default_params();
    cp.use_gpu = false;
    whisper_context *ctx = whisper_init_from_file_with_params(model, cp);
    if (!ctx) { fprintf(stderr, "stt: cannot load model %s\n", model); return 1; }
    auto ms = [](auto a, auto b) { return (long)std::chrono::duration_cast<std::chrono::milliseconds>(b - a).count(); };
    fprintf(stderr, "stt: model loaded in %ld ms\n", ms(t0, std::chrono::steady_clock::now()));

    std::vector<float> pcm;
    if (!server) {
        if (!read_pcm(file, pcm)) { fprintf(stderr, "stt: cannot read %s\n", file); return 1; }
        auto t1 = std::chrono::steady_clock::now();
        std::string t = transcribe(ctx, pcm, lang, threads, prompt);
        fprintf(stderr, "stt: %.1f s of audio in %ld ms\n", pcm.size() / 16000.0, ms(t1, std::chrono::steady_clock::now()));
        printf("%s\n", t.c_str());
    } else {
        char line[1024];
        printf("READY\n"); fflush(stdout);
        while (fgets(line, sizeof line, stdin)) {
            line[strcspn(line, "\r\n")] = 0;
            if (!*line) continue;
            const char *req_prompt = prompt;          // "path<TAB>words" gives words for this request
            char *tab = strchr(line, '\t');
            if (tab) { *tab = 0; req_prompt = tab + 1; }
            std::string text;
            if (read_pcm(line, pcm) && pcm.size() > 1600) text = transcribe(ctx, pcm, lang, threads, req_prompt);
            for (auto &c : text) if (c == '\n') c = ' ';
            printf("%s\n", text.c_str());
            fflush(stdout);
        }
    }
    whisper_free(ctx);
    return 0;
}
