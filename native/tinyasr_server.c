#define _POSIX_C_SOURCE 200809L

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "tinyasr.h"
#include "tinylid.h"

#define SAMPLE_RATE 16000U
#define CHUNK_SAMPLES (SAMPLE_RATE * 10U)
#define DETECT_SAMPLES (SAMPLE_RATE * 30U)

static void json_string(const char *value) {
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)value; *p; ++p) {
        switch (*p) {
            case '"': fputs("\\\"", stdout); break;
            case '\\': fputs("\\\\", stdout); break;
            case '\n': fputs("\\n", stdout); break;
            case '\r': fputs("\\r", stdout); break;
            case '\t': fputs("\\t", stdout); break;
            default:
                if (*p < 0x20) printf("\\u%04x", (unsigned int)*p);
                else putchar(*p);
        }
    }
    putchar('"');
}

static void emit_error(const char *message) {
    fputs("{\"event\":\"error\",\"message\":", stdout);
    json_string(message ? message : "unknown tinyasr error");
    fputs("}\n", stdout);
    fflush(stdout);
}

static unsigned char *read_file(const char *path, size_t *length) {
    FILE *file = fopen(path, "rb");
    if (!file) return NULL;
    if (fseek(file, 0, SEEK_END) != 0) {
        fclose(file);
        return NULL;
    }
    long size = ftell(file);
    if (size <= 0 || fseek(file, 0, SEEK_SET) != 0) {
        fclose(file);
        return NULL;
    }
    unsigned char *data = (unsigned char *)malloc((size_t)size);
    if (!data) {
        fclose(file);
        return NULL;
    }
    if (fread(data, 1, (size_t)size, file) != (size_t)size) {
        free(data);
        fclose(file);
        return NULL;
    }
    fclose(file);
    *length = (size_t)size;
    return data;
}

static void drain_file(tinyasr_file *transcription) {
    const char *words;
    while ((words = tinyasr_file_next(transcription)) != NULL) {
        fputs("{\"event\":\"piece\",\"words\":", stdout);
        fputs(words, stdout);
        fputs("}\n", stdout);
        fflush(stdout);
    }
}

static void detect_language(TinylidModel *lid, FILE *audio, char selected[32]) {
    float *sample = (float *)malloc((size_t)DETECT_SAMPLES * sizeof(float));
    if (!sample) return;

    size_t count = fread(sample, sizeof(float), DETECT_SAMPLES, audio);
    rewind(audio);
    if (count >= SAMPLE_RATE / 2U) {
        float probability = 0.0f;
        char language[32] = {0};
        int detected = tinylid_detect(
            lid, sample, count, "en,ru,uk",
            language, sizeof(language), &probability
        );
        if (detected == 1 && probability >= 0.30f && language[0]) {
            snprintf(selected, 32, "%s", language);
        }
    }
    free(sample);
}

static int transcribe_one(
    tinyasr_models *models,
    TinylidModel *lid,
    const char *default_language,
    uint32_t beam,
    const char *path
) {
    FILE *audio = fopen(path, "rb");
    if (!audio) {
        emit_error("Could not open decoded audio");
        return 0;
    }
    if (fseek(audio, 0, SEEK_END) != 0) {
        fclose(audio);
        emit_error("Could not inspect decoded audio");
        return 0;
    }
    long byte_count = ftell(audio);
    if (byte_count <= 0 || byte_count % (long)sizeof(float) != 0) {
        fclose(audio);
        emit_error("Decoded audio is empty or malformed");
        return 0;
    }
    rewind(audio);

    char language[32] = {0};
    if (strcmp(default_language, "auto") == 0) {
        snprintf(language, sizeof(language), "ru");
        if (lid) detect_language(lid, audio, language);
    } else {
        snprintf(language, sizeof(language), "%s", default_language);
    }

    char error[512] = {0};
    tinyasr_file *transcription = tinyasr_file_new(
        models, language, beam, error, sizeof(error)
    );
    if (!transcription) {
        fclose(audio);
        emit_error(error[0] ? error : "Could not create tinyasr transcription");
        return 0;
    }

    float *buffer = (float *)malloc((size_t)CHUNK_SAMPLES * sizeof(float));
    if (!buffer) {
        tinyasr_file_free(transcription);
        fclose(audio);
        emit_error("Not enough memory for an audio chunk");
        return 0;
    }

    size_t count;
    while ((count = fread(buffer, sizeof(float), CHUNK_SAMPLES, audio)) > 0) {
        tinyasr_file_push(transcription, buffer, count);
        drain_file(transcription);
    }

    int read_error = ferror(audio);
    free(buffer);
    fclose(audio);
    if (read_error) {
        tinyasr_file_free(transcription);
        emit_error("Could not read decoded audio");
        return 0;
    }

    tinyasr_file_finish(transcription);
    drain_file(transcription);
    tinyasr_file_free(transcription);

    double duration = (double)byte_count / (double)sizeof(float) / (double)SAMPLE_RATE;
    printf("{\"event\":\"done\",\"duration\":%.3f,\"language\":", duration);
    json_string(language);
    fputs("}\n", stdout);
    fflush(stdout);
    return 1;
}

int main(int argc, char **argv) {
    if (argc != 7) {
        emit_error("Invalid tinyasr worker arguments");
        return 2;
    }
    setvbuf(stdout, NULL, _IOLBF, 0);

    const char *asr_path = argv[1];
    const char *vad_path = argv[2];
    const char *para_path = argv[3];
    const char *lid_path = argv[4];
    const char *language = argv[5];
    char *end = NULL;
    unsigned long requested_beam = strtoul(argv[6], &end, 10);
    uint32_t beam = (end && *end == '\0' && requested_beam > 0 && requested_beam <= 8)
        ? (uint32_t)requested_beam : 2U;

    char error[512] = {0};
    tinyasr_models *models = tinyasr_load_file(
        asr_path, vad_path, error, sizeof(error)
    );
    if (!models) {
        emit_error(error[0] ? error : "Could not load tinyasr models");
        return 2;
    }

    if (strcmp(para_path, "-") != 0) {
        error[0] = '\0';
        if (!tinyasr_set_para_file(models, para_path, error, sizeof(error))) {
            emit_error(error[0] ? error : "Could not load tinypar model");
            tinyasr_free(models);
            return 2;
        }
    }

    TinylidModel *lid = NULL;
    if (strcmp(language, "auto") == 0) {
        size_t lid_size = 0;
        unsigned char *lid_data = read_file(lid_path, &lid_size);
        if (!lid_data) {
            emit_error("Could not read tinylid model");
            tinyasr_free(models);
            return 2;
        }
        lid = tinylid_load(lid_data, lid_size);
        free(lid_data);
        if (!lid) {
            emit_error("Could not load tinylid model");
            tinyasr_free(models);
            return 2;
        }

        size_t vad_size = 0;
        unsigned char *vad_data = read_file(vad_path, &vad_size);
        if (!vad_data || tinylid_set_vad(lid, vad_data, vad_size) != 0) {
            free(vad_data);
            emit_error("Could not initialize voice activity detection for tinylid");
            tinylid_free(lid);
            tinyasr_free(models);
            return 2;
        }
        free(vad_data);
    }

    char languages[256] = {0};
    size_t used = 0;
    for (uint32_t i = 0; i < tinyasr_lang_count(models); ++i) {
        const char *code = tinyasr_lang(models, i);
        if (!code) continue;
        int written = snprintf(
            languages + used, sizeof(languages) - used,
            "%s%s", used ? "," : "", code
        );
        if (written < 0 || (size_t)written >= sizeof(languages) - used) break;
        used += (size_t)written;
    }

    printf("{\"event\":\"ready\",\"version\":%u,\"languages\":", tinyasr_version());
    json_string(languages);
    fputs("}\n", stdout);
    fflush(stdout);

    char line[8192];
    while (fgets(line, sizeof(line), stdin)) {
        size_t length = strlen(line);
        while (length && (line[length - 1] == '\n' || line[length - 1] == '\r')) {
            line[--length] = '\0';
        }
        if (length) transcribe_one(models, lid, language, beam, line);
    }

    if (lid) tinylid_free(lid);
    tinyasr_free(models);
    return 0;
}
