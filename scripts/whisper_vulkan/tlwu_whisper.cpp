/* #783: a flat C API over whisper.cpp for tinglongwu.asr_vulkan (ctypes).
 * whisper_full() takes `struct whisper_full_params` by value and its layout changes between whisper.cpp versions, so
 * Python never builds that struct: this file is compiled against the pinned whisper.h and only plain types cross.
 * C++ so no exception (std::bad_alloc in whisper_init_state, ...) crosses the C ABI into Python. */
#include <cstring>
#include <vector>
#include "whisper.h"

#ifdef _WIN32
#define TLWU_API extern "C" __declspec(dllexport)
#else
#define TLWU_API extern "C" __attribute__((visibility("default")))
#endif

#define TLWU_WHISPER_ABI 1

TLWU_API int tlwu_whisper_abi(void) { return TLWU_WHISPER_ABI; }

TLWU_API void * tlwu_whisper_init(const char * model_path, int use_gpu) {
    struct whisper_context_params cp = whisper_context_default_params();
    cp.use_gpu = use_gpu != 0;
    try {
        return whisper_init_from_file_with_params(model_path, cp);
    } catch (...) {
        return nullptr;
    }
}

TLWU_API void tlwu_whisper_free(void * ctx) {
    if (ctx) whisper_free((struct whisper_context *) ctx);
}

/* #2312: whisper.cpp keeps the last call's audio_ctx in its state, and its language detection (inside whisper_full
 * with "auto", and in tlwu_whisper_lang_detect) encodes with that stale value because whisper_full applies the new one
 * only after detecting. So a fitted window never outlives the call that asked for it: this puts the full window back.
 * There is no setter in whisper.h; whisper_full over 100 ms without new samples stores audio_ctx = 0 and returns before
 * its first encode (its loop stops when only 100 ms are left), so it costs no GPU work. It clears the results: run it
 * after they are copied out. */
struct full_window_after {
    struct whisper_context * ctx;
    bool active;
    ~full_window_after() {
        if (!active) return;
        struct whisper_full_params p = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
        p.print_progress = false;
        p.language = "en"; /* not "auto": that would run a detection pass */
        p.duration_ms = 100;
        p.audio_ctx = 0;
        try {
            whisper_full(ctx, p, nullptr, 0);
        } catch (...) {
        }
    }
};

/* 0 = ok (text may be empty), < 0 = whisper_full failed. lang: a code or "auto". lang_out gets the used code.
 * #2312, optional symbol (the ABI stays 1): audio_ctx = encoder positions, 50 per second (0 = the full 30 s; audio past
 * the window is not heard, the caller fits it), max_tokens = cap on decoded tokens (0 = none), temperature_inc = step
 * of the repeated decodes of a hard segment (0 = one pass only, < 0 = whisper.cpp's default). */
TLWU_API int tlwu_whisper_transcribe2(void * vctx, const float * pcm, int n_samples, const char * lang, int n_threads,
                                      int audio_ctx, int max_tokens, float temperature_inc,
                                      char * text, int text_len, char * lang_out, int lang_out_len,
                                      float * no_speech, float * avg_logprob) {
    struct whisper_context * ctx = (struct whisper_context *) vctx;
    if (audio_ctx < 0 || audio_ctx >= whisper_model_n_audio_ctx(ctx)) audio_ctx = 0;
    struct whisper_full_params p = whisper_full_default_params(WHISPER_SAMPLING_GREEDY);
    p.print_progress = false;
    p.print_realtime = false;
    p.print_timestamps = false;
    p.print_special = false;
    p.no_timestamps = true;
    p.language = (lang && lang[0]) ? lang : "auto";
    if (n_threads > 0) p.n_threads = n_threads;
    p.audio_ctx = audio_ctx;
    p.max_tokens = max_tokens > 0 ? max_tokens : 0;
    if (temperature_inc >= 0.0f) p.temperature_inc = temperature_inc;
    if (text_len > 0) text[0] = '\0';
    if (lang_out_len > 0) lang_out[0] = '\0';
    *no_speech = 0.0f;
    *avg_logprob = 0.0f;
    const full_window_after restore{ctx, audio_ctx > 0};
    try {
        if (whisper_full(ctx, p, pcm, n_samples) != 0) return -1;
    } catch (...) {
        return -2;
    }

    const whisper_token eot = whisper_token_eot(ctx);
    size_t used = 0;
    double logsum = 0.0;
    int ntok = 0;
    const int nseg = whisper_full_n_segments(ctx);
    for (int s = 0; s < nseg; ++s) {
        const char * seg = whisper_full_get_segment_text(ctx, s);
        size_t len = seg ? strlen(seg) : 0;
        if (text_len > 0 && used + len >= (size_t) text_len) len = (size_t) text_len - 1 - used;
        if (len > 0) { memcpy(text + used, seg, len); used += len; text[used] = '\0'; }
        const float ns = whisper_full_get_segment_no_speech_prob(ctx, s);
        if (s == 0 || ns > *no_speech) *no_speech = ns;
        for (int t = 0; t < whisper_full_n_tokens(ctx, s); ++t) {
            whisper_token_data d = whisper_full_get_token_data(ctx, s, t);
            if (d.id < eot) { logsum += d.plog; ++ntok; }  /* text tokens only, like faster-whisper's avg_logprob */
        }
    }
    if (ntok > 0) *avg_logprob = (float) (logsum / ntok);
    const char * code = whisper_lang_str(whisper_full_lang_id(ctx));
    if (code && lang_out_len > 0) { strncpy(lang_out, code, (size_t) lang_out_len - 1); lang_out[lang_out_len - 1] = '\0'; }
    return 0;
}

/* The full window, no token cap, whisper.cpp's own repeated decodes. */
TLWU_API int tlwu_whisper_transcribe(void * vctx, const float * pcm, int n_samples, const char * lang, int n_threads,
                                     char * text, int text_len, char * lang_out, int lang_out_len,
                                     float * no_speech, float * avg_logprob) {
    return tlwu_whisper_transcribe2(vctx, pcm, n_samples, lang, n_threads, 0, 0, -1.0f, text, text_len, lang_out,
                                    lang_out_len, no_speech, avg_logprob);
}

/* #2118: language detection only (one encoder pass, no decode), for the speak side's leak check. 0 = ok, < 0 =
 * failed. lang_out gets the most probable code, *prob its probability. Optional symbol: the ABI stays 1, and an older
 * library without it only means Python skips the check. */
TLWU_API int tlwu_whisper_lang_detect(void * vctx, const float * pcm, int n_samples, int n_threads,
                                      char * lang_out, int lang_out_len, float * prob) {
    struct whisper_context * ctx = (struct whisper_context *) vctx;
    const int nt = n_threads > 0 ? n_threads : 1;
    if (lang_out_len > 0) lang_out[0] = '\0';
    *prob = 0.0f;
    try {
        if (whisper_pcm_to_mel(ctx, pcm, n_samples, nt) != 0) return -1;
        std::vector<float> probs((size_t) whisper_lang_max_id() + 1, 0.0f);
        const int id = whisper_lang_auto_detect(ctx, 0, nt, probs.data());
        if (id < 0) return -1;
        *prob = probs[(size_t) id];
        const char * code = whisper_lang_str(id);
        if (code && lang_out_len > 0) { strncpy(lang_out, code, (size_t) lang_out_len - 1); lang_out[lang_out_len - 1] = '\0'; }
    } catch (...) {
        return -2;
    }
    return 0;
}
