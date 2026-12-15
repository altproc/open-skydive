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

#include "virtual-keyboard-unstable-v1-client-protocol.h"
#include "wlr-virtual-pointer-unstable-v1-client-protocol.h"

/* XKB modifier masks */
#define MOD_SHIFT   (1u << 0)
#define MOD_LOCK    (1u << 1)
#define MOD_CTRL    (1u << 2)
#define MOD_ALT     (1u << 3)
#define MOD_SUPER   (1u << 6)

/* Guaranteed-unused Linux evdev keycodes for dynamic non-ASCII (e.g. Cyrillic) keysyms */
#define EVDEV_DYN_START 195
#define EVDEV_DYN_COUNT 5

struct std_key {
    uint32_t evdev;
    const char *xkb_name;
    uint32_t sym_normal;
    uint32_t sym_shift; /* 0 if single-level */
    const char *xkb_sym_normal;
    const char *xkb_sym_shift; /* NULL if single-level */
};

/* Standard Linux evdev US QWERTY keys */
static const struct std_key STD_KEYS[] = {
    { 1,   "ESC",  0xFF1B, 0,      "Escape",       NULL },
    { 2,   "AE01", '1',    '!',    "1",            "exclam" },
    { 3,   "AE02", '2',    '@',    "2",            "at" },
    { 4,   "AE03", '3',    '#',    "3",            "numbersign" },
    { 5,   "AE04", '4',    '$',    "4",            "dollar" },
    { 6,   "AE05", '5',    '%',    "5",            "percent" },
    { 7,   "AE06", '6',    '^',    "6",            "asciicircum" },
    { 8,   "AE07", '7',    '&',    "7",            "ampersand" },
    { 9,   "AE08", '8',    '*',    "8",            "asterisk" },
    { 10,  "AE09", '9',    '(',    "9",            "parenleft" },
    { 11,  "AE10", '0',    ')',    "0",            "parenright" },
    { 12,  "AE11", '-',    '_',    "minus",        "underscore" },
    { 13,  "AE12", '=',    '+',    "equal",        "plus" },
    { 14,  "BKSP", 0xFF08, 0,      "BackSpace",    NULL },
    { 15,  "TAB",  0xFF09, 0,      "Tab",          NULL },
    { 16,  "AD01", 'q',    'Q',    "q",            "Q" },
    { 17,  "AD02", 'w',    'W',    "w",            "W" },
    { 18,  "AD03", 'e',    'E',    "e",            "E" },
    { 19,  "AD04", 'r',    'R',    "r",            "R" },
    { 20,  "AD05", 't',    'T',    "t",            "T" },
    { 21,  "AD06", 'y',    'Y',    "y",            "Y" },
    { 22,  "AD07", 'u',    'U',    "u",            "U" },
    { 23,  "AD08", 'i',    'I',    "i",            "I" },
    { 24,  "AD09", 'o',    'O',    "o",            "O" },
    { 25,  "AD10", 'p',    'P',    "p",            "P" },
    { 26,  "AD11", '[',    '{',    "bracketleft",  "braceleft" },
    { 27,  "AD12", ']',    '}',    "bracketright", "braceright" },
    { 28,  "RTRN", 0xFF0D, 0,      "Return",       NULL },
    { 29,  "LCTL", 0xFFE3, 0,      "Control_L",    NULL },
    { 30,  "AC01", 'a',    'A',    "a",            "A" },
    { 31,  "AC02", 's',    'S',    "s",            "S" },
    { 32,  "AC03", 'd',    'D',    "d",            "D" },
    { 33,  "AC04", 'f',    'F',    "f",            "F" },
    { 34,  "AC05", 'g',    'G',    "g",            "G" },
    { 35,  "AC06", 'h',    'H',    "h",            "H" },
    { 36,  "AC07", 'j',    'J',    "j",            "J" },
    { 37,  "AC08", 'k',    'K',    "k",            "K" },
    { 38,  "AC09", 'l',    'L',    "l",            "L" },
    { 39,  "AC10", ';',    ':',    "semicolon",    "colon" },
    { 40,  "AC11", '\'',   '"',    "apostrophe",   "quotedbl" },
    { 41,  "TLDE", '`',    '~',    "grave",        "asciitilde" },
    { 42,  "LFSH", 0xFFE1, 0,      "Shift_L",      NULL },
    { 43,  "BKSL", '\\',   '|',    "backslash",    "bar" },
    { 44,  "AB01", 'z',    'Z',    "z",            "Z" },
    { 45,  "AB02", 'x',    'X',    "x",            "X" },
    { 46,  "AB03", 'c',    'C',    "c",            "C" },
    { 47,  "AB04", 'v',    'V',    "v",            "V" },
    { 48,  "AB05", 'b',    'B',    "b",            "B" },
    { 49,  "AB06", 'n',    'N',    "n",            "N" },
    { 50,  "AB07", 'm',    'M',    "m",            "M" },
    { 51,  "AB08", ',',    '<',    "comma",        "less" },
    { 52,  "AB09", '.',    '>',    "period",       "greater" },
    { 53,  "AB10", '/',    '?',    "slash",        "question" },
    { 54,  "RTSH", 0xFFE2, 0,      "Shift_R",      NULL },
    { 56,  "LALT", 0xFFE9, 0,      "Alt_L",        NULL },
    { 57,  "SPCE", 0x0020, 0,      "space",        NULL },
    { 58,  "CAPS", 0xFFE5, 0,      "Caps_Lock",    NULL },
    { 59,  "FK01", 0xFFBE, 0,      "F1",           NULL },
    { 60,  "FK02", 0xFFBF, 0,      "F2",           NULL },
    { 61,  "FK03", 0xFFC0, 0,      "F3",           NULL },
    { 62,  "FK04", 0xFFC1, 0,      "F4",           NULL },
    { 63,  "FK05", 0xFFC2, 0,      "F5",           NULL },
    { 64,  "FK06", 0xFFC3, 0,      "F6",           NULL },
    { 65,  "FK07", 0xFFC4, 0,      "F7",           NULL },
    { 66,  "FK08", 0xFFC5, 0,      "F8",           NULL },
    { 67,  "FK09", 0xFFC6, 0,      "F9",           NULL },
    { 68,  "FK10", 0xFFC7, 0,      "F10",          NULL },
    { 87,  "FK11", 0xFFC8, 0,      "F11",          NULL },
    { 88,  "FK12", 0xFFC9, 0,      "F12",          NULL },
    { 97,  "RCTL", 0xFFE4, 0,      "Control_R",    NULL },
    { 99,  "PRSC", 0xFF61, 0,      "Print",        NULL },
    { 100, "RALT", 0xFFEA, 0,      "Alt_R",        NULL },
    { 102, "HOME", 0xFF50, 0,      "Home",         NULL },
    { 103, "UP",   0xFF52, 0,      "Up",           NULL },
    { 104, "PGUP", 0xFF55, 0,      "Prior",        NULL },
    { 105, "LEFT", 0xFF51, 0,      "Left",         NULL },
    { 106, "RGHT", 0xFF53, 0,      "Right",        NULL },
    { 107, "END",  0xFF57, 0,      "End",          NULL },
    { 108, "DOWN", 0xFF54, 0,      "Down",         NULL },
    { 109, "PGDN", 0xFF56, 0,      "Next",         NULL },
    { 110, "INS",  0xFF63, 0,      "Insert",       NULL },
    { 111, "DELE", 0xFFFF, 0,      "Delete",       NULL },
    { 119, "PAUS", 0xFF13, 0,      "Pause",        NULL },
    { 125, "LWIN", 0xFFEB, 0,      "Super_L",      NULL },
    { 126, "RWIN", 0xFFEC, 0,      "Super_R",      NULL },
    { 127, "MENU", 0xFF67, 0,      "Menu",         NULL },
    { 183, "FK13", 0xFFCA, 0,      "F13",          NULL },
    { 184, "FK14", 0xFFCB, 0,      "F14",          NULL },
    { 185, "FK15", 0xFFCC, 0,      "F15",          NULL },
    { 186, "FK16", 0xFFCD, 0,      "F16",          NULL },
    { 187, "FK17", 0xFFCE, 0,      "F17",          NULL },
    { 188, "FK18", 0xFFCF, 0,      "F18",          NULL },
    { 189, "FK19", 0xFFD0, 0,      "F19",          NULL },
    { 190, "FK20", 0xFFD1, 0,      "F20",          NULL },
};

#define STD_KEY_COUNT ((int)(sizeof(STD_KEYS) / sizeof(STD_KEYS[0])))

struct app {
    struct wl_display *display;
    struct wl_registry *registry;
    struct wl_seat *seat;
    struct zwlr_virtual_pointer_manager_v1 *pointer_mgr;
    struct zwp_virtual_keyboard_manager_v1 *keyboard_mgr;
    struct zwlr_virtual_pointer_v1 *pointer;
    struct zwp_virtual_keyboard_v1 *keyboard;

    uint32_t mods_depressed;
    bool auto_shift_active;
    uint32_t dyn_keysyms[EVDEV_DYN_COUNT];
    int dyn_next;
    bool keymap_uploaded;
};

static uint32_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)((uint64_t)ts.tv_sec * 1000ull + (uint64_t)ts.tv_nsec / 1000000ull);
}

static void registry_global(void *data, struct wl_registry *reg, uint32_t name,
                            const char *iface, uint32_t version) {
    struct app *app = (struct app *)data;
    if (strcmp(iface, wl_seat_interface.name) == 0 && !app->seat) {
        uint32_t v = version < 5 ? version : 5;
        app->seat = wl_registry_bind(reg, name, &wl_seat_interface, v);
    } else if (strcmp(iface, zwlr_virtual_pointer_manager_v1_interface.name) == 0) {
        uint32_t v = version < 2 ? version : 2;
        app->pointer_mgr = wl_registry_bind(reg, name, &zwlr_virtual_pointer_manager_v1_interface, v);
    } else if (strcmp(iface, zwp_virtual_keyboard_manager_v1_interface.name) == 0) {
        app->keyboard_mgr = wl_registry_bind(reg, name, &zwp_virtual_keyboard_manager_v1_interface, 1);
    }
}

static void registry_global_remove(void *data, struct wl_registry *reg, uint32_t name) {
    (void)data; (void)reg; (void)name;
}

static const struct wl_registry_listener registry_listener = {
    .global = registry_global,
    .global_remove = registry_global_remove,
};

static bool upload_keymap(struct app *app) {
    int fd = memfd_create("dexter-xkb-keymap", MFD_CLOEXEC);
    if (fd < 0) return false;
    FILE *f = fdopen(dup(fd), "w");
    if (!f) {
        close(fd);
        return false;
    }

    fprintf(f, "xkb_keymap {\n");
    fprintf(f, "xkb_keycodes \"evdev_dexter\" {\n");
    fprintf(f, "  minimum = 8;\n  maximum = 255;\n");
    for (int i = 0; i < STD_KEY_COUNT; i++) {
        fprintf(f, "  <%s> = %u;\n", STD_KEYS[i].xkb_name, STD_KEYS[i].evdev + 8u);
    }
    for (int i = 0; i < EVDEV_DYN_COUNT; i++) {
        if (app->dyn_keysyms[i] != 0) {
            uint32_t xkb_kc = (uint32_t)(EVDEV_DYN_START + i + 8);
            fprintf(f, "  <DYN%d> = %u;\n", i, xkb_kc);
        }
    }
    fprintf(f, "};\n");

    fprintf(f, "xkb_types \"complete\" {\n");
    fprintf(f, "  virtual_modifiers Alt, Super;\n");
    fprintf(f, "  type \"ONE_LEVEL\" {\n");
    fprintf(f, "    modifiers = none;\n");
    fprintf(f, "    level_name[Level1] = \"Any\";\n");
    fprintf(f, "  };\n");
    fprintf(f, "  type \"TWO_LEVEL\" {\n");
    fprintf(f, "    modifiers = Shift;\n");
    fprintf(f, "    map[Shift] = Level2;\n");
    fprintf(f, "    level_name[Level1] = \"Base\";\n");
    fprintf(f, "    level_name[Level2] = \"Shift\";\n");
    fprintf(f, "  };\n");
    fprintf(f, "};\n");

    fprintf(f, "xkb_compatibility \"complete\" {\n");
    fprintf(f, "  virtual_modifiers Alt, Super;\n");
    fprintf(f, "  interpret Any+AnyOf(all) { action = SetMods(modifiers=modMapMods,clearLocks); };\n");
    fprintf(f, "};\n");

    fprintf(f, "xkb_symbols \"us_dexter\" {\n");
    for (int i = 0; i < STD_KEY_COUNT; i++) {
        if (STD_KEYS[i].xkb_sym_shift) {
            fprintf(f, "  key <%s> { type=\"TWO_LEVEL\", [ %s, %s ] };\n",
                    STD_KEYS[i].xkb_name, STD_KEYS[i].xkb_sym_normal, STD_KEYS[i].xkb_sym_shift);
        } else {
            fprintf(f, "  key <%s> { [ %s ] };\n", STD_KEYS[i].xkb_name, STD_KEYS[i].xkb_sym_normal);
        }
    }
    fprintf(f, "  modifier_map Shift   { <LFSH>, <RTSH> };\n");
    fprintf(f, "  modifier_map Lock    { <CAPS> };\n");
    fprintf(f, "  modifier_map Control { <LCTL>, <RCTL> };\n");
    fprintf(f, "  modifier_map Mod1    { <LALT>, <RALT> };\n");
    fprintf(f, "  modifier_map Mod4    { <LWIN>, <RWIN> };\n");
    for (int i = 0; i < EVDEV_DYN_COUNT; i++) {
        if (app->dyn_keysyms[i] != 0) {
            fprintf(f, "  key <DYN%d> { [ 0x%08x ] };\n", i, app->dyn_keysyms[i]);
        }
    }
    fprintf(f, "};\n};\n");
    fputc('\0', f);
    fflush(f);

    off_t size = lseek(fd, 0, SEEK_END);
    fclose(f);
    if (size <= 0) {
        close(fd);
        return false;
    }
    lseek(fd, 0, SEEK_SET);
    zwp_virtual_keyboard_v1_keymap(app->keyboard, WL_KEYBOARD_KEYMAP_FORMAT_XKB_V1, fd, (uint32_t)size);
    close(fd);
    /* Restore depressed modifiers because uploading a keymap resets compositor XKB state */
    if (app->mods_depressed != 0) {
        zwp_virtual_keyboard_v1_modifiers(app->keyboard, app->mods_depressed, 0, 0, 0);
    }
    app->keymap_uploaded = true;
    return true;
}

static int modifier_for_keysym(uint32_t sym, uint32_t *mod_bit) {
    switch (sym) {
        case 0xFFE1: *mod_bit = MOD_SHIFT; return 42;  /* KEY_LEFTSHIFT */
        case 0xFFE2: *mod_bit = MOD_SHIFT; return 54;  /* KEY_RIGHTSHIFT */
        case 0xFFE3: *mod_bit = MOD_CTRL;  return 29;  /* KEY_LEFTCTRL */
        case 0xFFE4: *mod_bit = MOD_CTRL;  return 97;  /* KEY_RIGHTCTRL */
        case 0xFFE9: *mod_bit = MOD_ALT;   return 56;  /* KEY_LEFTALT */
        case 0xFFEA: *mod_bit = MOD_ALT;   return 100; /* KEY_RIGHTALT */
        case 0xFFEB: *mod_bit = MOD_SUPER; return 125; /* KEY_LEFTMETA */
        case 0xFFEC: *mod_bit = MOD_SUPER; return 126; /* KEY_RIGHTMETA */
        default: return -1;
    }
}

static bool find_std_key(uint32_t sym, uint32_t *evdev_out, bool *needs_shift_out) {
    for (int i = 0; i < STD_KEY_COUNT; i++) {
        if (STD_KEYS[i].sym_normal == sym) {
            *evdev_out = STD_KEYS[i].evdev;
            *needs_shift_out = false;
            return true;
        }
        if (STD_KEYS[i].sym_shift != 0 && STD_KEYS[i].sym_shift == sym) {
            *evdev_out = STD_KEYS[i].evdev;
            *needs_shift_out = true;
            return true;
        }
    }
    return false;
}

static int ensure_dyn_evdev(struct app *app, uint32_t sym) {
    for (int i = 0; i < EVDEV_DYN_COUNT; i++) {
        if (app->dyn_keysyms[i] == sym) {
            return EVDEV_DYN_START + i;
        }
    }
    int slot = app->dyn_next;
    app->dyn_next = (app->dyn_next + 1) % EVDEV_DYN_COUNT;
    app->dyn_keysyms[slot] = sym;
    if (!upload_keymap(app)) return -1;
    wl_display_roundtrip(app->display);
    return EVDEV_DYN_START + slot;
}

static bool handle_key(struct app *app, uint32_t sym, uint32_t state) {
    if (!app->keymap_uploaded) {
        if (!upload_keymap(app)) return false;
    }

    uint32_t mod_bit = 0;
    int mod_evdev = modifier_for_keysym(sym, &mod_bit);
    if (mod_evdev >= 0) {
        if (state) {
            app->mods_depressed |= mod_bit;
        } else {
            app->mods_depressed &= ~mod_bit;
        }
        zwp_virtual_keyboard_v1_key(app->keyboard, now_ms(), (uint32_t)mod_evdev, state);
        zwp_virtual_keyboard_v1_modifiers(app->keyboard, app->mods_depressed, 0, 0, 0);
        return true;
    }

    uint32_t evdev = 0;
    bool needs_shift = false;
    if (find_std_key(sym, &evdev, &needs_shift)) {
        if (needs_shift && state && !(app->mods_depressed & MOD_SHIFT)) {
            app->auto_shift_active = true;
            zwp_virtual_keyboard_v1_key(app->keyboard, now_ms(), 42u, 1u);
            zwp_virtual_keyboard_v1_modifiers(app->keyboard, app->mods_depressed | MOD_SHIFT, 0, 0, 0);
        }
        zwp_virtual_keyboard_v1_key(app->keyboard, now_ms(), evdev, state);
        if (needs_shift && !state && app->auto_shift_active) {
            app->auto_shift_active = false;
            zwp_virtual_keyboard_v1_key(app->keyboard, now_ms(), 42u, 0u);
            zwp_virtual_keyboard_v1_modifiers(app->keyboard, app->mods_depressed, 0, 0, 0);
        }
        return true;
    }

    /* Non-ASCII / Unicode keysym (e.g. Cyrillic) */
    int dyn_evdev = ensure_dyn_evdev(app, sym);
    if (dyn_evdev < 0) return false;
    zwp_virtual_keyboard_v1_key(app->keyboard, now_ms(), (uint32_t)dyn_evdev, state);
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

    if (!app.seat || !app.pointer_mgr || !app.keyboard_mgr) {
        fprintf(stderr, "missing Wayland globals: seat=%p ptr=%p kbd=%p\n",
                (void *)app.seat, (void *)app.pointer_mgr, (void *)app.keyboard_mgr);
        return 1;
    }

    app.pointer = zwlr_virtual_pointer_manager_v1_create_virtual_pointer(app.pointer_mgr, app.seat);
    app.keyboard = zwp_virtual_keyboard_manager_v1_create_virtual_keyboard(app.keyboard_mgr, app.seat);
    upload_keymap(&app);
    wl_display_roundtrip(app.display);

    char line[256];
    while (fgets(line, sizeof(line), stdin) != NULL) {
        uint32_t a, b, c, d;
        int32_t s;
        if (strncmp(line, "quit", 4) == 0) {
            break;
        } else if (sscanf(line, "move %u %u %u %u", &a, &b, &c, &d) == 4) {
            zwlr_virtual_pointer_v1_motion_absolute(app.pointer, now_ms(), a, b, c, d);
            zwlr_virtual_pointer_v1_frame(app.pointer);
        } else if (sscanf(line, "btn %u %u", &a, &b) == 2) {
            zwlr_virtual_pointer_v1_button(app.pointer, now_ms(), a, b);
            zwlr_virtual_pointer_v1_frame(app.pointer);
        } else if (sscanf(line, "scroll %d", &s) == 1) {
            if (s != 0) {
                zwlr_virtual_pointer_v1_axis_source(app.pointer, WL_POINTER_AXIS_SOURCE_WHEEL);
                zwlr_virtual_pointer_v1_axis_discrete(
                    app.pointer, now_ms(), WL_POINTER_AXIS_VERTICAL_SCROLL,
                    wl_fixed_from_double((double)s * 15.0), s);
                zwlr_virtual_pointer_v1_frame(app.pointer);
            }
        } else if (sscanf(line, "key %x %u", &a, &b) == 2) {
            if (!handle_key(&app, a, b)) {
                fprintf(stdout, "err key\n");
                fflush(stdout);
                continue;
            }
        } else if (strncmp(line, "clearmods", 9) == 0) {
            app.mods_depressed = 0;
            app.auto_shift_active = false;
            zwp_virtual_keyboard_v1_modifiers(app.keyboard, 0, 0, 0, 0);
        } else {
            fprintf(stdout, "err unknown\n");
            fflush(stdout);
            continue;
        }
        if (wl_display_roundtrip(app.display) < 0) {
            fprintf(stderr, "Wayland display roundtrip failed\n");
            return 2;
        }
        fprintf(stdout, "ok\n");
        fflush(stdout);
    }

    if (app.pointer) zwlr_virtual_pointer_v1_destroy(app.pointer);
    if (app.keyboard) zwp_virtual_keyboard_v1_destroy(app.keyboard);
    if (app.pointer_mgr) zwlr_virtual_pointer_manager_v1_destroy(app.pointer_mgr);
    if (app.keyboard_mgr) zwp_virtual_keyboard_manager_v1_destroy(app.keyboard_mgr);
    if (app.seat) wl_seat_destroy(app.seat);
    if (app.registry) wl_registry_destroy(app.registry);
    wl_display_disconnect(app.display);
    return 0;
}
