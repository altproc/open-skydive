#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#include <wayland-client.h>

#include "wlr-screencopy-unstable-v1-client-protocol.h"

#define MAX_OUTPUTS 16
#define HEADER_MAGIC "DXHC"
#define PROTOCOL_VERSION 1u

/* Format codes sent to Python (always converted to 4-byte BGRA or native 8-bit) */
#define OUT_FMT_BGRA8 1u /* B, G, R, A/X */
#define OUT_FMT_RGBA8 2u /* R, G, B, A/X */

struct output_entry {
    struct wl_output *wl_output;
    uint32_t global_name;
    char name[128];
};

struct shm_buf {
    struct wl_buffer *buffer;
    void *data;
    size_t size;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t format;
};

struct capture_state {
    bool has_preferred;
    bool has_any;
    uint32_t width;
    uint32_t height;
    uint32_t stride;
    uint32_t format;
    bool buffer_done;
    bool ready;
    bool failed;
    uint32_t flags;
};

struct app {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_shm *shm;
    struct zwlr_screencopy_manager_v1 *screencopy;
    struct output_entry outputs[MAX_OUTPUTS];
    int output_count;
    struct shm_buf buf;
    uint8_t *conv_buf;
    size_t conv_cap;
};

static uint64_t monotonic_ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint64_t)ts.tv_sec * 1000000000ull + (uint64_t)ts.tv_nsec;
}

static bool write_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    while (len > 0) {
        ssize_t n = write(fd, p, len);
        if (n < 0) {
            if (errno == EINTR) continue;
            return false;
        }
        p += (size_t)n;
        len -= (size_t)n;
    }
    return true;
}

static void output_geometry(void *data, struct wl_output *out, int32_t x, int32_t y,
                            int32_t pw, int32_t ph, int32_t subpixel,
                            const char *make, const char *model, int32_t transform) {
    (void)data; (void)out; (void)x; (void)y; (void)pw; (void)ph;
    (void)subpixel; (void)make; (void)model; (void)transform;
}

static void output_mode(void *data, struct wl_output *out, uint32_t flags,
                        int32_t w, int32_t h, int32_t refresh) {
    (void)data; (void)out; (void)flags; (void)w; (void)h; (void)refresh;
}

static void output_done(void *data, struct wl_output *out) {
    (void)data; (void)out;
}

static void output_scale(void *data, struct wl_output *out, int32_t factor) {
    (void)data; (void)out; (void)factor;
}

static void output_name(void *data, struct wl_output *out, const char *name) {
    (void)out;
    struct output_entry *entry = (struct output_entry *)data;
    snprintf(entry->name, sizeof(entry->name), "%s", name ? name : "");
}

static void output_description(void *data, struct wl_output *out, const char *desc) {
    (void)data; (void)out; (void)desc;
}

static const struct wl_output_listener output_listener = {
    .geometry = output_geometry,
    .mode = output_mode,
    .done = output_done,
    .scale = output_scale,
    .name = output_name,
    .description = output_description,
};

static void registry_global(void *data, struct wl_registry *reg, uint32_t name,
                            const char *iface, uint32_t version) {
    struct app *app = (struct app *)data;
    if (strcmp(iface, wl_shm_interface.name) == 0) {
        app->shm = wl_registry_bind(reg, name, &wl_shm_interface, 1);
    } else if (strcmp(iface, zwlr_screencopy_manager_v1_interface.name) == 0) {
        uint32_t v = version < 3 ? version : 3;
        app->screencopy = wl_registry_bind(reg, name, &zwlr_screencopy_manager_v1_interface, v);
    } else if (strcmp(iface, wl_output_interface.name) == 0 && app->output_count < MAX_OUTPUTS) {
        uint32_t v = version < 4 ? version : 4;
        struct output_entry *e = &app->outputs[app->output_count++];
        memset(e, 0, sizeof(*e));
        e->global_name = name;
        e->wl_output = wl_registry_bind(reg, name, &wl_output_interface, v);
        wl_output_add_listener(e->wl_output, &output_listener, e);
    }
}

static void registry_global_remove(void *data, struct wl_registry *reg, uint32_t name) {
    (void)data; (void)reg; (void)name;
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_global,
    .global_remove = registry_global_remove,
};

static bool is_preferred_format(uint32_t fmt) {
    return fmt == WL_SHM_FORMAT_XRGB8888 || fmt == WL_SHM_FORMAT_ARGB8888 ||
           fmt == WL_SHM_FORMAT_XBGR8888 || fmt == WL_SHM_FORMAT_ABGR8888;
}

static bool is_supported_format(uint32_t fmt) {
    return is_preferred_format(fmt) ||
           fmt == WL_SHM_FORMAT_XRGB2101010 || fmt == WL_SHM_FORMAT_ARGB2101010 ||
           fmt == WL_SHM_FORMAT_XBGR2101010 || fmt == WL_SHM_FORMAT_ABGR2101010;
}

static void frame_buffer(void *data, struct zwlr_screencopy_frame_v1 *frame,
                         uint32_t format, uint32_t width, uint32_t height, uint32_t stride) {
    (void)frame;
    struct capture_state *st = (struct capture_state *)data;
    if (!is_supported_format(format)) return;
    if (st->has_preferred) return;
    if (is_preferred_format(format) || !st->has_any) {
        st->format = format;
        st->width = width;
        st->height = height;
        st->stride = stride;
        st->has_any = true;
        if (is_preferred_format(format)) st->has_preferred = true;
    }
}

static void frame_flags(void *data, struct zwlr_screencopy_frame_v1 *frame, uint32_t flags) {
    (void)frame;
    struct capture_state *st = (struct capture_state *)data;
    st->flags = flags;
}

static void frame_ready(void *data, struct zwlr_screencopy_frame_v1 *frame,
                        uint32_t tv_sec_hi, uint32_t tv_sec_lo, uint32_t tv_nsec) {
    (void)frame; (void)tv_sec_hi; (void)tv_sec_lo; (void)tv_nsec;
    struct capture_state *st = (struct capture_state *)data;
    st->ready = true;
}

static void frame_failed(void *data, struct zwlr_screencopy_frame_v1 *frame) {
    (void)frame;
    struct capture_state *st = (struct capture_state *)data;
    st->failed = true;
}

static void frame_damage(void *data, struct zwlr_screencopy_frame_v1 *frame,
                         uint32_t x, uint32_t y, uint32_t w, uint32_t h) {
    (void)data; (void)frame; (void)x; (void)y; (void)w; (void)h;
}

static void frame_linux_dmabuf(void *data, struct zwlr_screencopy_frame_v1 *frame,
                               uint32_t format, uint32_t width, uint32_t height) {
    (void)data; (void)frame; (void)format; (void)width; (void)height;
}

static void frame_buffer_done(void *data, struct zwlr_screencopy_frame_v1 *frame) {
    (void)frame;
    struct capture_state *st = (struct capture_state *)data;
    st->buffer_done = true;
}

static const struct zwlr_screencopy_frame_v1_listener frame_listener = {
    .buffer = frame_buffer,
    .flags = frame_flags,
    .ready = frame_ready,
    .failed = frame_failed,
    .damage = frame_damage,
    .linux_dmabuf = frame_linux_dmabuf,
    .buffer_done = frame_buffer_done,
};

static void destroy_shm_buf(struct shm_buf *b) {
    if (b->buffer) {
        wl_buffer_destroy(b->buffer);
        b->buffer = NULL;
    }
    if (b->data && b->data != MAP_FAILED) {
        munmap(b->data, b->size);
        b->data = NULL;
    }
    b->size = 0;
    b->width = b->height = b->stride = b->format = 0;
}

static bool ensure_shm_buf(struct app *app, uint32_t width, uint32_t height,
                           uint32_t stride, uint32_t format) {
    if (app->buf.buffer && app->buf.width == width && app->buf.height == height &&
        app->buf.stride == stride && app->buf.format == format) {
        return true;
    }
    destroy_shm_buf(&app->buf);
    size_t size = (size_t)stride * (size_t)height;
    int fd = memfd_create("dexter-screencopy", MFD_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "memfd_create failed: %s\n", strerror(errno));
        return false;
    }
    if (ftruncate(fd, (off_t)size) < 0) {
        fprintf(stderr, "ftruncate failed: %s\n", strerror(errno));
        close(fd);
        return false;
    }
    void *data = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    if (data == MAP_FAILED) {
        fprintf(stderr, "mmap failed: %s\n", strerror(errno));
        close(fd);
        return false;
    }
    struct wl_shm_pool *pool = wl_shm_create_pool(app->shm, fd, (int32_t)size);
    close(fd);
    if (!pool) {
        munmap(data, size);
        return false;
    }
    struct wl_buffer *buffer = wl_shm_pool_create_buffer(
        pool, 0, (int32_t)width, (int32_t)height, (int32_t)stride, format);
    wl_shm_pool_destroy(pool);
    if (!buffer) {
        munmap(data, size);
        return false;
    }
    app->buf.buffer = buffer;
    app->buf.data = data;
    app->buf.size = size;
    app->buf.width = width;
    app->buf.height = height;
    app->buf.stride = stride;
    app->buf.format = format;
    return true;
}

static struct wl_output *find_output(struct app *app, const char *name) {
    if (app->output_count == 0) return NULL;
    if (!name || name[0] == '\0') return app->outputs[0].wl_output;
    for (int i = 0; i < app->output_count; i++) {
        if (strcmp(app->outputs[i].name, name) == 0) {
            return app->outputs[i].wl_output;
        }
    }
    return app->outputs[0].wl_output;
}

static bool capture_once(struct app *app, const char *output_name_req) {
    struct wl_output *target = find_output(app, output_name_req);
    if (!target) {
        fprintf(stderr, "no wl_output available\n");
        return false;
    }

    struct capture_state st;
    memset(&st, 0, sizeof(st));

    struct zwlr_screencopy_frame_v1 *frame =
        zwlr_screencopy_manager_v1_capture_output(app->screencopy, 1, target);
    zwlr_screencopy_frame_v1_add_listener(frame, &frame_listener, &st);

    /* Wait for buffer_done (or buffer in v1/v2) */
    while (!st.buffer_done && !st.failed) {
        if (wl_display_dispatch(app->display) < 0) {
            zwlr_screencopy_frame_v1_destroy(frame);
            return false;
        }
        if (st.has_any && zwlr_screencopy_manager_v1_get_version(app->screencopy) < 3) {
            break;
        }
    }
    if (st.failed || !st.has_any) {
        fprintf(stderr, "screencopy failed before copy (has_any=%d)\n", st.has_any);
        zwlr_screencopy_frame_v1_destroy(frame);
        return false;
    }

    if (!ensure_shm_buf(app, st.width, st.height, st.stride, st.format)) {
        zwlr_screencopy_frame_v1_destroy(frame);
        return false;
    }

    zwlr_screencopy_frame_v1_copy(frame, app->buf.buffer);
    while (!st.ready && !st.failed) {
        if (wl_display_dispatch(app->display) < 0) {
            zwlr_screencopy_frame_v1_destroy(frame);
            return false;
        }
    }
    zwlr_screencopy_frame_v1_destroy(frame);

    if (st.failed) {
        fprintf(stderr, "screencopy copy failed\n");
        return false;
    }

    uint64_t at_ns = monotonic_ns();
    const uint8_t *payload = (const uint8_t *)app->buf.data;
    uint32_t out_stride = st.stride;
    uint32_t out_fmt = OUT_FMT_BGRA8;
    size_t payload_len = app->buf.size;

    if (st.format == WL_SHM_FORMAT_XRGB8888 || st.format == WL_SHM_FORMAT_ARGB8888) {
        /* Little-endian memory layout is B, G, R, A/X */
        out_fmt = OUT_FMT_BGRA8;
    } else if (st.format == WL_SHM_FORMAT_XBGR8888 || st.format == WL_SHM_FORMAT_ABGR8888) {
        /* Little-endian memory layout is R, G, B, A/X */
        out_fmt = OUT_FMT_RGBA8;
    } else {
        /* 10-bit packed formats -> convert to 8-bit BGRA */
        out_stride = st.width * 4u;
        payload_len = (size_t)out_stride * (size_t)st.height;
        if (app->conv_cap < payload_len) {
            uint8_t *nb = (uint8_t *)realloc(app->conv_buf, payload_len);
            if (!nb) return false;
            app->conv_buf = nb;
            app->conv_cap = payload_len;
        }
        bool is_bgr = (st.format == WL_SHM_FORMAT_XBGR2101010 || st.format == WL_SHM_FORMAT_ABGR2101010);
        for (uint32_t y = 0; y < st.height; y++) {
            const uint32_t *src = (const uint32_t *)((const uint8_t *)app->buf.data + (size_t)y * st.stride);
            uint8_t *dst = app->conv_buf + (size_t)y * out_stride;
            for (uint32_t x = 0; x < st.width; x++) {
                uint32_t p = src[x];
                uint8_t c0 = (uint8_t)((p & 0x3FFu) >> 2);
                uint8_t c1 = (uint8_t)(((p >> 10) & 0x3FFu) >> 2);
                uint8_t c2 = (uint8_t)(((p >> 20) & 0x3FFu) >> 2);
                if (is_bgr) {
                    /* bits: R=0..9, G=10..19, B=20..29 -> BGRA */
                    dst[x * 4 + 0] = c2;
                    dst[x * 4 + 1] = c1;
                    dst[x * 4 + 2] = c0;
                    dst[x * 4 + 3] = 255;
                } else {
                    /* bits: B=0..9, G=10..19, R=20..29 -> BGRA */
                    dst[x * 4 + 0] = c0;
                    dst[x * 4 + 1] = c1;
                    dst[x * 4 + 2] = c2;
                    dst[x * 4 + 3] = 255;
                }
            }
        }
        payload = app->conv_buf;
        out_fmt = OUT_FMT_BGRA8;
    }

    struct {
        char magic[4];
        uint32_t version;
        uint32_t width;
        uint32_t height;
        uint32_t stride;
        uint32_t format;
        uint32_t flags;
        uint32_t reserved;
        uint64_t at_ns;
        uint64_t length;
    } hdr;
    memcpy(hdr.magic, HEADER_MAGIC, 4);
    hdr.version = PROTOCOL_VERSION;
    hdr.width = st.width;
    hdr.height = st.height;
    hdr.stride = out_stride;
    hdr.format = out_fmt;
    hdr.flags = st.flags;
    hdr.reserved = 0;
    hdr.at_ns = at_ns;
    hdr.length = (uint64_t)payload_len;

    if (!write_all(STDOUT_FILENO, &hdr, sizeof(hdr))) return false;
    if (!write_all(STDOUT_FILENO, payload, payload_len)) return false;
    return true;
}

int main(void) {
    struct app app;
    memset(&app, 0, sizeof(app));

    app.display = wl_display_connect(NULL);
    if (!app.display) {
        fprintf(stderr, "failed to connect to Wayland display\n");
        return 1;
    }
    app.registry = wl_display_get_registry(app.display);
    wl_registry_add_listener(app.registry, &registry_listener, &app);
    wl_display_roundtrip(app.display);
    wl_display_roundtrip(app.display);

    if (!app.shm || !app.screencopy) {
        fprintf(stderr, "missing wl_shm (%p) or zwlr_screencopy_manager_v1 (%p)\n",
                (void *)app.shm, (void *)app.screencopy);
        return 1;
    }

    char line[256];
    while (fgets(line, sizeof(line), stdin) != NULL) {
        size_t len = strlen(line);
        while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r')) {
            line[--len] = '\0';
        }
        if (strcmp(line, "quit") == 0) break;
        if (strncmp(line, "frame", 5) == 0) {
            const char *out_name = "";
            if (line[5] == ' ') out_name = line + 6;
            if (!capture_once(&app, out_name)) {
                return 2;
            }
        }
    }

    destroy_shm_buf(&app.buf);
    free(app.conv_buf);
    if (app.screencopy) zwlr_screencopy_manager_v1_destroy(app.screencopy);
    if (app.shm) wl_shm_destroy(app.shm);
    if (app.registry) wl_registry_destroy(app.registry);
    wl_display_disconnect(app.display);
    return 0;
}
