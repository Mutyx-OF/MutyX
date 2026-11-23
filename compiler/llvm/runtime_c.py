"""The freestanding native runtime for the MutyX LLVM back end.

The runtime is plain C with no includes and no libc: it talks to the OS with
three primitives only (write, exit and, on Windows, ``WriteFile``).  Clang
compiles it *for the selected target*, so one IR module plus this file produces
a Windows PE executable, a Linux ELF or a FreeBSD ELF from the same MutyX
source.

Design notes
------------
* Memory comes from a static 64 MiB arena in ``.bss``; there is no ``free``.
  The native back end therefore leaks Text temporaries by design (documented in
  ``docs/llvm.md``).  A real allocator/GC for native code is future work.
* ``Decimal`` printing uses six fractional digits with trailing zeros trimmed
  (``2.5``, ``4.0``) and switches to exponential form outside ``1e-4..1e18``.
  The VM prints ``repr(float64)``; both are documented, and the native form is
  deterministic.
* Standard input is read one byte at a time from a 512-byte refill buffer, so
  ``core.read_line`` never over-reads and works the same with a pipe or a
  console.  A line longer than the heap allows is impossible: the arena is
  finite by design.
* Panics print a MutyX runtime code (``MTX4001``/``MTX4003``/``MTX4005``/
  ``MTX4007``/``MTX4009``) to stderr and exit with status 1, matching
  managed-mode behaviour.  Native messages are fixed strings, not formatted
  values, so they are shorter than the managed ones but carry the same code.
"""

from __future__ import annotations

from runtime.limits import ARENA_BYTES, READ_BYTES_LIMIT

_SOURCE = r"""
/* MutyX native runtime - freestanding, no libc, portable across targets. */
typedef long long i64;
typedef unsigned long long u64;
typedef int i32;
typedef unsigned int u32;
typedef unsigned char u8;
typedef unsigned long ulong;

#define MUTYX_NULL ((void *)0)

/* ------------------------------------------------------------------ */
/* OS layer: the only platform-specific code in the runtime.           */
/* ------------------------------------------------------------------ */
#if defined(_WIN32)
__declspec(dllimport) void *__stdcall GetStdHandle(ulong handle);
__declspec(dllimport) i32 __stdcall WriteFile(void *handle, const void *buffer,
                                              ulong length, ulong *written,
                                              void *overlapped);
__declspec(dllimport) i32 __stdcall ReadFile(void *handle, void *buffer,
                                             ulong length, ulong *read_bytes,
                                             void *overlapped);
__declspec(dllimport) void *__stdcall CreateFileA(const char *name, u32 access,
                                                 u32 share, void *security,
                                                 u32 disposition, u32 flags,
                                                 void *template_file);
__declspec(dllimport) i32 __stdcall CloseHandle(void *handle);
__declspec(dllimport) u32 __stdcall GetFileAttributesA(const char *name);
__declspec(dllimport) void __stdcall ExitProcess(u32 code);
__declspec(dllimport) i32 __stdcall GetConsoleMode(void *handle, ulong *mode);
__declspec(dllimport) i32 __stdcall GetConsoleScreenBufferInfo(void *handle,
                                                             void *info);
__declspec(dllimport) i32 __stdcall ReadConsoleInputA(void *handle,
                                                      void *records,
                                                      ulong length,
                                                      ulong *count);
__declspec(dllimport) u32 __stdcall GetEnvironmentVariableA(const char *name,
                                                          char *buffer,
                                                          u32 size);
__declspec(dllimport) u32 __stdcall GetTickCount(void);
__declspec(dllimport) void __stdcall Sleep(u32 milliseconds);

static void os_write(i32 fd, const char *data, u64 length) {
    ulong written = 0;
    ulong id = (fd == 2) ? (ulong)-12 : (ulong)-11;
    void *handle = GetStdHandle(id);
    if (handle == MUTYX_NULL || handle == (void *)(i64)-1) return;
    WriteFile(handle, data, (ulong)length, &written, MUTYX_NULL);
}

static i64 os_read(i32 fd, char *buffer, u64 length) {
    ulong read_bytes = 0;
    void *handle = GetStdHandle((ulong)-10);  /* STD_INPUT_HANDLE */
    (void)fd;
    if (handle == MUTYX_NULL || handle == (void *)(i64)-1) return 0;
    if (!ReadFile(handle, buffer, (ulong)length, &read_bytes, MUTYX_NULL)) {
        return 0;
    }
    return (i64)read_bytes;
}

static i64 os_open(const char *path) {
    void *handle = CreateFileA(path, 0x80000000u, 1u, MUTYX_NULL, 3u, 0x80u,
                               MUTYX_NULL);
    if (handle == (void *)(i64)-1) return -1;
    return (i64)handle;
}

static i64 os_read_handle(i64 handle, char *buffer, i64 length) {
    ulong read_bytes = 0;
    if (!ReadFile((void *)handle, buffer, (ulong)length, &read_bytes,
                  MUTYX_NULL)) {
        return 0;
    }
    return (i64)read_bytes;
}

static void os_close(i64 handle) { CloseHandle((void *)handle); }

/* Create (or truncate) a file for writing: only the bitmap snapshot uses it. */
static i64 os_create(const char *path) {
    void *handle = CreateFileA(path, 0x40000000u, 0u, MUTYX_NULL, 2u, 0x80u,
                               MUTYX_NULL);
    if (handle == (void *)(i64)-1) return -1;
    return (i64)handle;
}

static void os_write_handle(i64 handle, const char *data, u64 length) {
    ulong written = 0;
    WriteFile((void *)handle, data, (ulong)length, &written, MUTYX_NULL);
}

static i32 os_file_exists(const char *path) {
    return GetFileAttributesA(path) != 0xFFFFFFFFu;
}

/* Console input: 1 when stdin is a real console, so a key can be polled. */
static i32 os_is_console(void) {
    ulong mode = 0;
    void *handle = GetStdHandle((ulong)-10);
    if (handle == MUTYX_NULL || handle == (void *)(i64)-1) return 0;
    return GetConsoleMode(handle, &mode) ? 1 : 0;
}

/* The runtime has no i16/u16 typedefs, so the Windows field widths are spelled
   out: the layout matters, it is a Win32 struct. */
typedef struct {
    short size_x;
    short size_y;
    short cursor_x;
    short cursor_y;
    unsigned short attributes;
    short left;
    short top;
    short right;
    short bottom;
    short max_x;
    short max_y;
} os_console_info;

/* Visible window size in character cells.  A redirected stdout fails the
   query, and the answer is then 80x24 - exactly what managed mode reports for
   a pipe, so headless output stays comparable byte for byte. */
static void os_console_size(i32 *width, i32 *height) {
    os_console_info info;
    void *handle = GetStdHandle((ulong)-11);
    *width = 80;
    *height = 24;
    if (handle == MUTYX_NULL || handle == (void *)(i64)-1) return;
    if (!GetConsoleScreenBufferInfo(handle, &info)) return;
    i32 columns = info.right - info.left + 1;
    i32 rows = info.bottom - info.top + 1;
    if (columns > 0 && columns < 1000) *width = columns;
    if (rows > 0 && rows < 1000) *height = rows;
}

/* `time.millis` has to be finer than the 15.6 ms tick: the shell paces a
   240 Hz loop on it, and `GetTickCount` would round every four-millisecond
   frame up to the next tick (62 fps).  The counter is the performance
   counter (monotonic, sub-microsecond) anchored once to the wall clock, so
   it still reads Unix epoch milliseconds like the managed runtime and the
   desktop's clock shows real UTC rather than time since boot. */
typedef struct {
    u32 low;
    u32 high;
} os_filetime;

__declspec(dllimport) void __stdcall GetSystemTimeAsFileTime(os_filetime *stamp);
__declspec(dllimport) i32 __stdcall QueryPerformanceCounter(i64 *counter);
__declspec(dllimport) i32 __stdcall QueryPerformanceFrequency(i64 *frequency);

static i64 os_millis(void) {
    static i64 frequency = 0;
    static i64 anchor = -1;
    static i64 anchor_ticks = 0;
    os_filetime stamp;
    i64 ticks;
    u64 since_1601;
    if (frequency == 0 && !QueryPerformanceFrequency(&frequency)) frequency = -1;
    if (frequency <= 0 || !QueryPerformanceCounter(&ticks)) {
        return (i64)GetTickCount();
    }
    if (anchor < 0) {
        GetSystemTimeAsFileTime(&stamp);
        since_1601 = ((u64)stamp.high << 32) | (u64)stamp.low;
        anchor = (i64)(since_1601 / 10000u) - 11644473600000LL;
        anchor_ticks = ticks;
    }
    if (ticks < anchor_ticks) anchor_ticks = ticks;
    return anchor + (ticks - anchor_ticks) * 1000 / frequency;
}

static void os_sleep(i64 milliseconds) {
    if (milliseconds > 0) Sleep((u32)milliseconds);
}

static __attribute__((noreturn)) void os_exit(i32 code) {
    ExitProcess((u32)code);
    for (;;) {}
}
#else
#if defined(__FreeBSD__)
#define MUTYX_SYS_READ 3
#define MUTYX_SYS_WRITE 4
#define MUTYX_SYS_OPEN 5
#define MUTYX_SYS_CLOSE 6
#define MUTYX_SYS_EXIT 1
#define MUTYX_SYS_CLOCK 232
#define MUTYX_SYS_NANOSLEEP 240
#else
#define MUTYX_SYS_READ 0
#define MUTYX_SYS_WRITE 1
#define MUTYX_SYS_OPEN 2
#define MUTYX_SYS_CLOSE 3
#define MUTYX_SYS_EXIT 60
#define MUTYX_SYS_CLOCK 228
#define MUTYX_SYS_NANOSLEEP 35
#endif

static i64 os_syscall3(i64 number, i64 a, i64 b, i64 c) {
    i64 result;
    __asm__ volatile("syscall"
                     : "=a"(result)
                     : "a"(number), "D"(a), "S"(b), "d"(c)
                     : "rcx", "r11", "memory");
    return result;
}

static void os_write(i32 fd, const char *data, u64 length) {
    os_syscall3(MUTYX_SYS_WRITE, (i64)fd, (i64)data, (i64)length);
}

static i64 os_open(const char *path) {
    return os_syscall3(MUTYX_SYS_OPEN, (i64)path, 0, 0);
}

static i64 os_read_handle(i64 handle, char *buffer, i64 length) {
    i64 result = os_syscall3(MUTYX_SYS_READ, handle, (i64)buffer, length);
    if (result < 0) return 0;
    return result;
}

/* Standard input is just another descriptor on the ELF targets. */
static i64 os_read(i32 fd, char *buffer, u64 length) {
    return os_read_handle((i64)fd, buffer, (i64)length);
}

static void os_close(i64 handle) {
    os_syscall3(MUTYX_SYS_CLOSE, handle, 0, 0);
}

static i32 os_file_exists(const char *path) {
    i64 handle = os_open(path);
    if (handle < 0) return 0;
    os_close(handle);
    return 1;
}

/* The ELF targets have no keyboard layer yet: no console, no keys. */
static i32 os_is_console(void) { return 0; }

struct os_winsize {
    unsigned short rows;
    unsigned short cols;
    unsigned short xpixel;
    unsigned short ypixel;
};

/* TIOCGWINSZ on stdout.  A pipe returns an error and keeps 80x24, matching
   managed mode's fallback. */
static void os_console_size(i32 *width, i32 *height) {
    struct os_winsize size;
    *width = 80;
    *height = 24;
#if defined(__FreeBSD__)
    if (os_syscall3(54, 1, 0x40087468, (i64)&size) != 0) return;
#else
    if (os_syscall3(16, 1, 0x5413, (i64)&size) != 0) return;
#endif
    if (size.cols > 0) *width = (i32)size.cols;
    if (size.rows > 0) *height = (i32)size.rows;
}

struct os_timespec {
    i64 seconds;
    i64 nanos;
};

static i64 os_millis(void) {
    struct os_timespec now;
    if (os_syscall3(MUTYX_SYS_CLOCK, 0, (i64)&now, 0) < 0) return 0;
    return now.seconds * 1000 + now.nanos / 1000000;
}

static void os_sleep(i64 milliseconds) {
    if (milliseconds <= 0) return;
    struct os_timespec request;
    request.seconds = milliseconds / 1000;
    request.nanos = (milliseconds % 1000) * 1000000;
    os_syscall3(MUTYX_SYS_NANOSLEEP, (i64)&request, 0, 0);
}

static __attribute__((noreturn)) void os_exit(i32 code) {
    os_syscall3(MUTYX_SYS_EXIT, (i64)code, 0, 0);
    for (;;) {}
}
#endif

/* ------------------------------------------------------------------ */
/* Memory: bump allocator over a static arena.                         */
/* ------------------------------------------------------------------ */
static u8 g_arena[@ARENA_BYTES@u];
static u64 g_arena_used = 0;

static u64 s_len(const char *text) {
    u64 length = 0;
    while (text[length] != 0) length++;
    return length;
}

static void rt_write(const char *data, u64 length) { os_write(1, data, length); }
static void rt_error(const char *data, u64 length) { os_write(2, data, length); }
static void rt_text(const char *text) { rt_write(text, s_len(text)); }

void *mutyx_alloc(u64 size) {
    u64 aligned = (size + 15u) & ~15ull;
    if (g_arena_used + aligned > (u64)sizeof(g_arena)) {
        const char *message = "MutyX runtime error: native arena exhausted\n";
        rt_error(message, s_len(message));
        os_exit(70);
    }
    void *block = &g_arena[g_arena_used];
    g_arena_used += aligned;
    return block;
}

void *memcpy(void *destination, const void *source, u64 count) {
    u8 *to = (u8 *)destination;
    const u8 *from = (const u8 *)source;
    for (u64 index = 0; index < count; index++) to[index] = from[index];
    return destination;
}

void *memset(void *destination, i32 value, u64 count) {
    u8 *to = (u8 *)destination;
    for (u64 index = 0; index < count; index++) to[index] = (u8)value;
    return destination;
}

static __attribute__((noreturn)) void rt_fail(const char *message) {
    rt_error(message, s_len(message));
    rt_error("\n", 1);
    os_exit(1);
}

/* The same failure with the offending path appended.  "Cannot open file" alone
   is a puzzle; "Cannot open file: doom1.wad" is an answer.  Managed mode has
   always named the file, so this keeps the two modes readable the same way. */
static __attribute__((noreturn)) void rt_fail_path(const char *message, const char *path) {
    rt_error(message, s_len(message));
    rt_error(path, s_len(path));
    rt_error("\n", 1);
    os_exit(1);
}

__attribute__((noreturn)) void mutyx_panic_overflow(void) {
    rt_fail("MutyX runtime error MTX4003: Number overflow");
    for (;;) {}
}

__attribute__((noreturn)) void mutyx_panic_divzero(void) {
    rt_fail("MutyX runtime error MTX4001: Division by zero");
    for (;;) {}
}

__attribute__((noreturn)) void mutyx_panic_shift(void) {
    rt_fail("MutyX runtime error MTX4011: Shift count is outside 0..63");
    for (;;) {}
}

/* math.sqrt is the llvm.sqrt.f64 instruction (no libm), so the VM's MTX4010
   for a negative operand has to be raised here before the square root. */
__attribute__((noreturn)) void mutyx_panic_sqrt(void) {
    rt_fail("MutyX runtime error MTX4010: math.sqrt requires a non-negative value");
    for (;;) {}
}

__attribute__((noreturn)) void mutyx_assert_failed(const char *message) {
    const char *prefix = "MutyX runtime error MTX4005: assertion failed: ";
    rt_error(prefix, s_len(prefix));
    rt_error(message, s_len(message));
    rt_error("\n", 1);
    os_exit(1);
    for (;;) {}
}

/* ------------------------------------------------------------------ */
/* Decimal -> Number: math.floor / math.ceil / math.round (MTX4010)    */
/* ------------------------------------------------------------------ */
/* The VM raises MTX4010 for an infinite or NaN operand, so nothing here
   may hand a non-finite value to the hardware conversion (that is UB). */
static i64 mutyx_double_trunc(double value, const char *message) {
    if (value != value || value >= 9223372036854775807.0
        || value <= -9223372036854775807.0) {
        rt_fail(message);
        os_exit(1);
        for (;;) {}
    }
    return (i64)value;  /* C rounds towards zero, like the VM's int() */
}

i64 mutyx_floor(double value) {
    i64 truncated = mutyx_double_trunc(
        value, "MutyX runtime error MTX4010: math.floor requires a finite Decimal");
    if (value < (double)truncated) return truncated - 1;
    return truncated;
}

i64 mutyx_ceil(double value) {
    i64 truncated = mutyx_double_trunc(
        value, "MutyX runtime error MTX4010: math.ceil requires a finite Decimal");
    if (value > (double)truncated) return truncated + 1;
    return truncated;
}

/* Python's round(): a halfway value goes to the even neighbour. */
i64 mutyx_round(double value) {
    i64 truncated = mutyx_double_trunc(
        value, "MutyX runtime error MTX4010: math.round requires a finite Decimal");
    double fraction = value - (double)truncated;
    if (fraction > 0.5) return truncated + 1;
    if (fraction < -0.5) return truncated - 1;
    if (fraction == 0.5) return truncated % 2 != 0 ? truncated + 1 : truncated;
    if (fraction == -0.5) return truncated % 2 != 0 ? truncated - 1 : truncated;
    return truncated;
}

/* ------------------------------------------------------------------ */
/* Number formatting                                                   */
/* ------------------------------------------------------------------ */
static i32 fmt_i64(i64 value, char *out) {
    char digits[24];
    i32 count = 0;
    i32 index = 0;
    u64 magnitude;
    if (value < 0) {
        out[index++] = '-';
        magnitude = (u64)(-(value + 1)) + 1ull;
    } else {
        magnitude = (u64)value;
    }
    if (magnitude == 0) digits[count++] = '0';
    while (magnitude != 0) {
        digits[count++] = (char)('0' + (i32)(magnitude % 10ull));
        magnitude /= 10ull;
    }
    while (count > 0) out[index++] = digits[--count];
    return index;
}

static i32 fmt_u64_padded(u64 value, i32 width, char *out) {
    for (i32 position = width - 1; position >= 0; position--) {
        out[position] = (char)('0' + (i32)(value % 10ull));
        value /= 10ull;
    }
    return width;
}

static i32 fmt_f64(double value, char *out) {
    if (value != value) {
        out[0] = 'n'; out[1] = 'a'; out[2] = 'n';
        return 3;
    }
    if (value - value != 0.0) {
        if (value > 0.0) {
            out[0] = 'i'; out[1] = 'n'; out[2] = 'f';
            return 3;
        }
        out[0] = '-'; out[1] = 'i'; out[2] = 'n'; out[3] = 'f';
        return 4;
    }

    i32 index = 0;
    if (value < 0.0) {
        out[index++] = '-';
        value = -value;
    }
    if (value == 0.0) {
        out[index++] = '0';
        out[index++] = '.';
        out[index++] = '0';
        return index;
    }

    if (value >= 1.0e18 || value < 1.0e-4) {
        i32 exponent = 0;
        double mantissa = value;
        while (mantissa >= 10.0) { mantissa /= 10.0; exponent++; }
        while (mantissa < 1.0) { mantissa *= 10.0; exponent--; }
        u64 digits = (u64)(mantissa * 100000.0 + 0.5);
        if (digits >= 1000000ull) { digits /= 10ull; exponent++; }
        char buffer[6];
        fmt_u64_padded(digits, 6, buffer);
        i32 last = 6;
        while (last > 1 && buffer[last - 1] == '0') last--;
        out[index++] = buffer[0];
        out[index++] = '.';
        for (i32 position = 1; position < last; position++) {
            out[index++] = buffer[position];
        }
        out[index++] = 'e';
        out[index++] = (exponent < 0) ? '-' : '+';
        i32 magnitude = (exponent < 0) ? -exponent : exponent;
        if (magnitude < 10) out[index++] = '0';
        index += fmt_i64((i64)magnitude, out + index);
        return index;
    }

    u64 whole = (u64)value;
    double fraction = value - (double)whole;
    u64 scaled = (u64)(fraction * 1000000.0 + 0.5);
    if (scaled >= 1000000ull) {
        whole += 1ull;
        scaled = 0ull;
    }
    index += fmt_i64((i64)whole, out + index);
    if (scaled == 0ull) {
        out[index++] = '.';
        out[index++] = '0';
        return index;
    }
    char buffer[6];
    fmt_u64_padded(scaled, 6, buffer);
    i32 last = 6;
    while (last > 0 && buffer[last - 1] == '0') last--;
    out[index++] = '.';
    for (i32 position = 0; position < last; position++) {
        out[index++] = buffer[position];
    }
    return index;
}

/* ------------------------------------------------------------------ */
/* Input                                                               */
/* ------------------------------------------------------------------ */
static char g_input[512];
static i32 g_input_length = 0;
static i32 g_input_position = 0;

static i32 input_char(void) {
    if (g_input_position >= g_input_length) {
        i64 read_bytes = os_read(0, g_input, sizeof g_input);
        if (read_bytes <= 0) {
            g_input_length = 0;
            g_input_position = 0;
            return -1;
        }
        g_input_length = (i32)read_bytes;
        g_input_position = 0;
    }
    return (i32)(u8)g_input[g_input_position++];
}

/* ------------------------------------------------------------------ */
/* Clock, console and keyboard                                         */
/* ------------------------------------------------------------------ */
static char g_no_key[1] = {0};

i64 mutyx_millis(void) { return os_millis(); }

void mutyx_sleep(i64 milliseconds) { os_sleep(milliseconds); }

i32 mutyx_is_console(void) { return os_is_console(); }

i32 mutyx_console_width(void) {
    i32 width;
    i32 height;
    os_console_size(&width, &height);
    return width;
}

i32 mutyx_console_height(void) {
    i32 width;
    i32 height;
    os_console_size(&width, &height);
    return height;
}

#if defined(_WIN32)
/* 20 bytes: INPUT_RECORD for a key event (EventType, then KEY_EVENT_RECORD). */
typedef struct {
    u32 event_type;
    u32 key_down;
    unsigned short repeat;
    unsigned short virtual_key;
    unsigned short scan;
    unsigned short character;
    u32 control;
} os_key_record;

static char *os_key_text(u32 virtual_key) {
    if (virtual_key >= 0x41u && virtual_key <= 0x5Au) {
        char *letter = (char *)mutyx_alloc(2);
        letter[0] = (char)(virtual_key + 32u);
        letter[1] = 0;
        return letter;
    }
    if (virtual_key == 0x25u) return (char *)"left";
    if (virtual_key == 0x26u) return (char *)"up";
    if (virtual_key == 0x27u) return (char *)"right";
    if (virtual_key == 0x28u) return (char *)"down";
    if (virtual_key == 0x1Bu) return (char *)"escape";
    if (virtual_key == 0x20u) return (char *)"space";
    if (virtual_key == 0x0Du) return (char *)"enter";
    if (virtual_key == 0x10u) return (char *)"shift";
    return MUTYX_NULL;
}
#endif

/* Environment variable value, or "" when unset.  ELF targets have no
   environment plumbed through _start yet. */
char *mutyx_env(const char *name) {
#if defined(_WIN32)
    u64 capacity = 256;
    for (;;) {
        char *buffer = (char *)mutyx_alloc(capacity);
        u32 length = GetEnvironmentVariableA(name, buffer, (u32)capacity);
        if (length == 0) return g_no_key;
        if ((u64)length < capacity) return buffer;
        capacity = (u64)length + 1;
    }
#else
    (void)name;
    return g_no_key;
#endif
}

/* One waiting key as a lower-case name, or "" when nothing is pressed.
   Polling: this never blocks.  ELF targets have no console layer yet. */
char *mutyx_read_key(void) {
#if defined(_WIN32)
    os_key_record records[8];
    ulong count = 0;
    void *handle;
    u32 index;
    if (!os_is_console()) return g_no_key;
    handle = GetStdHandle((ulong)-10);
    if (handle == MUTYX_NULL || handle == (void *)(i64)-1) return g_no_key;
    if (!ReadConsoleInputA(handle, records, 8, &count)) return g_no_key;
    for (index = 0; index < count; index++) {
        char *name;
        if (records[index].event_type != 1u) continue;
        if (!records[index].key_down) continue;
        name = os_key_text((u32)records[index].virtual_key);
        if (name != MUTYX_NULL) return name;
    }
#endif
    return g_no_key;
}

/* One line of standard input, crlf stripped; "" at end of input. */
char *mutyx_read_line(void) {
    u64 capacity = 64;
    u64 length = 0;
    char *buffer = (char *)mutyx_alloc(capacity);
    for (;;) {
        i32 character = input_char();
        if (character < 0 || character == '\n') break;
        if (length + 1 >= capacity) {
            char *grown = (char *)mutyx_alloc(capacity * 2);
            for (u64 index = 0; index < length; index++) {
                grown[index] = buffer[index];
            }
            buffer = grown;
            capacity *= 2;
        }
        buffer[length++] = (char)character;
    }
    while (length > 0 && buffer[length - 1] == '\r') length--;
    buffer[length] = 0;
    return buffer;
}

/* ------------------------------------------------------------------ */
/* Output                                                              */
/* ------------------------------------------------------------------ */
void mutyx_write_text(const char *text) { rt_text(text); }

void mutyx_print_text(const char *text) {
    rt_text(text);
    rt_write("\n", 1);
}

void mutyx_print_i64(i64 value) {
    char buffer[32];
    i32 length = fmt_i64(value, buffer);
    rt_write(buffer, (u64)length);
    rt_write("\n", 1);
}

void mutyx_print_f64(double value) {
    char buffer[64];
    i32 length = fmt_f64(value, buffer);
    rt_write(buffer, (u64)length);
    rt_write("\n", 1);
}

void mutyx_print_bool(i32 value) {
    if (value != 0) rt_write("true\n", 5);
    else rt_write("false\n", 6);
}

/* ------------------------------------------------------------------ */
/* Text                                                               */
/* ------------------------------------------------------------------ */
char *mutyx_text_concat(const char *left, const char *right) {
    u64 left_length = s_len(left);
    u64 right_length = s_len(right);
    char *result = (char *)mutyx_alloc(left_length + right_length + 1);
    for (u64 index = 0; index < left_length; index++) result[index] = left[index];
    for (u64 index = 0; index <= right_length; index++) {
        result[left_length + index] = right[index];
    }
    return result;
}

i64 mutyx_text_cmp(const char *left, const char *right) {
    while (*left != 0 && *left == *right) {
        left++;
        right++;
    }
    return (i64)(u8)*left - (i64)(u8)*right;
}

i64 mutyx_text_len(const char *text) { return (i64)s_len(text); }

static char *text_copy(const char *source, u64 length) {
    char *result = (char *)mutyx_alloc(length + 1);
    for (u64 index = 0; index < length; index++) result[index] = source[index];
    result[length] = 0;
    return result;
}

static i32 is_space(char character) {
    return character == ' ' || character == '\t' ||
           character == '\n' || character == '\r';
}

i64 mutyx_text_code_at(const char *text, i64 index) {
    u64 length = s_len(text);
    if (index < 0 || (u64)index >= length) {
        rt_fail("MutyX runtime error MTX4009: Text index out of range");
    }
    return (i64)(u8)text[index];
}

/* ASCII only, matching managed mode: 128..255 would be two UTF-8 bytes and 0
   would terminate the string, so both modes reject those codes. */
char *mutyx_text_from_code(i64 code) {
    if (code < 1 || code > 127) {
        rt_fail("MutyX runtime error MTX4011: text.from_code needs ASCII 1..127");
    }
    char *result = (char *)mutyx_alloc(2);
    result[0] = (char)code;
    result[1] = 0;
    return result;
}

char *mutyx_text_trim(const char *text) {
    u64 start = 0;
    u64 end = s_len(text);
    while (start < end && is_space(text[start])) start++;
    while (end > start && is_space(text[end - 1])) end--;
    return text_copy(text + start, end - start);
}

char *mutyx_text_char_at(const char *text, i64 index) {
    u64 length = s_len(text);
    if (index < 0 || (u64)index >= length) {
        rt_fail("MutyX runtime error MTX4009: Text index out of range");
    }
    return text_copy(text + index, 1);
}

char *mutyx_text_slice(const char *text, i64 start, i64 end) {
    u64 length = s_len(text);
    if (start < 0 || end < start || (u64)end > length) {
        rt_fail("MutyX runtime error MTX4009: Text slice range is invalid");
    }
    return text_copy(text + start, (u64)(end - start));
}

i64 mutyx_text_index_of(const char *text, const char *needle) {
    u64 needle_length = s_len(needle);
    if (needle_length == 0) return 0;
    for (u64 index = 0; text[index] != 0; index++) {
        u64 offset = 0;
        while (offset < needle_length &&
               text[index + offset] == needle[offset]) {
            offset++;
        }
        if (offset == needle_length) return (i64)index;
    }
    return -1;
}

i32 mutyx_text_contains(const char *text, const char *needle) {
    return mutyx_text_index_of(text, needle) >= 0;
}

i32 mutyx_text_starts_with(const char *text, const char *prefix) {
    for (u64 index = 0; prefix[index] != 0; index++) {
        if (text[index] != prefix[index]) return 0;
    }
    return 1;
}

i32 mutyx_text_ends_with(const char *text, const char *suffix) {
    u64 text_length = s_len(text);
    u64 suffix_length = s_len(suffix);
    if (suffix_length > text_length) return 0;
    u64 offset = text_length - suffix_length;
    for (u64 index = 0; index < suffix_length; index++) {
        if (text[offset + index] != suffix[index]) return 0;
    }
    return 1;
}

char *mutyx_i64_to_text(i64 value) {
    char buffer[32];
    i32 length = fmt_i64(value, buffer);
    return text_copy(buffer, (u64)length);
}

char *mutyx_f64_to_text(double value) {
    char buffer[64];
    i32 length = fmt_f64(value, buffer);
    return text_copy(buffer, (u64)length);
}

char *mutyx_bool_to_text(i32 value) {
    return value != 0 ? (char *)"true" : (char *)"false";
}

/* ------------------------------------------------------------------ */
/* Parsing                                                             */
/* ------------------------------------------------------------------ */
i64 mutyx_parse_i64(const char *text) {
    while (is_space(*text)) text++;
    i32 negative = 0;
    if (*text == '-') { negative = 1; text++; }
    else if (*text == '+') { text++; }
    u64 value = 0;
    i32 digits = 0;
    while (*text >= '0' && *text <= '9') {
        value = value * 10ull + (u64)(*text - '0');
        digits = 1;
        text++;
    }
    while (is_space(*text)) text++;
    if (!digits || *text != 0) {
        rt_fail("MutyX runtime error MTX4007: cannot convert Text to Number");
    }
    return negative ? -(i64)value : (i64)value;
}

double mutyx_parse_f64(const char *text) {
    while (is_space(*text)) text++;
    i32 negative = 0;
    if (*text == '-') { negative = 1; text++; }
    else if (*text == '+') { text++; }
    double value = 0.0;
    i32 digits = 0;
    while (*text >= '0' && *text <= '9') {
        value = value * 10.0 + (double)(*text - '0');
        digits = 1;
        text++;
    }
    if (*text == '.') {
        text++;
        double scale = 0.1;
        while (*text >= '0' && *text <= '9') {
            value += (double)(*text - '0') * scale;
            scale *= 0.1;
            digits = 1;
            text++;
        }
    }
    while (is_space(*text)) text++;
    if (!digits || *text != 0) {
        rt_fail("MutyX runtime error MTX4007: cannot convert Text to Decimal");
    }
    return negative ? -value : value;
}

/* ------------------------------------------------------------------ */
/* Decimal remainder (MutyX '%' on Decimals)                           */
/* ------------------------------------------------------------------ */
double mutyx_fmod(double left, double right) {
    if (right == 0.0) mutyx_panic_divzero();
    double remainder = left < 0.0 ? -left : left;
    double divisor = right < 0.0 ? -right : right;
    if (divisor > remainder) return left;
    /* Binary long division: scale the divisor up once, then walk it back down.
       Cost is logarithmic in the quotient instead of linear, so `1e9 % 0.5`
       does not spin for a billion iterations. */
    double step = divisor;
    while (step * 2.0 <= remainder) step *= 2.0;
    while (step >= divisor) {
        if (remainder >= step) remainder -= step;
        step *= 0.5;
    }
    return left < 0.0 ? -remainder : remainder;
}

/* ------------------------------------------------------------------ */
/* Lists                                                               */
/* ------------------------------------------------------------------ */
/* Element kinds: 0 Number, 1 Decimal, 2 Text, 3 Boolean.  Elements are  */
/* boxed through i64 exactly like frame slots, so one layout serves all. */
typedef struct {
    i64 length;
    i64 capacity;
    i64 kind;
    i64 *items;
} mutyx_list;

static mutyx_list *list_reserve(i64 capacity, i64 kind) {
    mutyx_list *list = (mutyx_list *)mutyx_alloc(sizeof(mutyx_list));
    i64 reserved = capacity > 4 ? capacity : 4;
    list->length = 0;
    list->capacity = reserved;
    list->kind = kind;
    list->items = (i64 *)mutyx_alloc((u64)reserved * sizeof(i64));
    return list;
}

void *mutyx_list_new(i64 count, i64 kind) {
    mutyx_list *list = list_reserve(count, kind);
    list->length = count < 0 ? 0 : count;
    for (i64 index = 0; index < list->length; index++) {
        list->items[index] = 0;
    }
    return list;
}

i64 mutyx_list_len(const void *handle) {
    return ((const mutyx_list *)handle)->length;
}

static mutyx_list *list_checked(const void *handle, i64 index) {
    mutyx_list *list = (mutyx_list *)handle;
    if (index < 0 || index >= list->length) {
        rt_fail("MutyX runtime error MTX4013: List index out of range");
    }
    return list;
}

i64 mutyx_list_get(const void *handle, i64 index) {
    return list_checked(handle, index)->items[index];
}

void mutyx_list_set(const void *handle, i64 index, i64 value) {
    list_checked(handle, index)->items[index] = value;
}

/* Growth replaces the element block, never the header, so every alias of a
   list keeps seeing the same list (MutyX lists are passed by reference). */
void mutyx_list_push(void *handle, i64 value) {
    mutyx_list *list = (mutyx_list *)handle;
    if (list->length >= list->capacity) {
        i64 capacity = list->capacity * 2;
        i64 *items = (i64 *)mutyx_alloc((u64)capacity * sizeof(i64));
        for (i64 index = 0; index < list->length; index++) {
            items[index] = list->items[index];
        }
        list->items = items;
        list->capacity = capacity;
    }
    list->items[list->length++] = value;
}

/* ------------------------------------------------------------------ */
/* Text lists: text.split and collections.join (l_text.c equivalents)   */
/* ------------------------------------------------------------------ */
/* The VM raises MTX4011 for an empty separator, so this does too. The
   segment rules are Python's str.split: "".split(",") is [""], ",a," is
   ["", "a", ""], and adjacent separators leave an empty segment. */
char *mutyx_text_from_codes(const void *handle) {
    const mutyx_list *list = (const mutyx_list *)handle;
    u64 length = (u64)list->length;
    /* One allocation for the whole string: building a frame a character at a
       time allocated and copied per cell, which is what exhausted the arena. */
    char *result = (char *)mutyx_alloc(length + 1);
    for (u64 index = 0; index < length; index++) {
        i64 code = list->items[index];
        if (code < 1 || code > 127) {
            rt_fail("MutyX runtime error MTX4011: text.from_codes needs ASCII 1..127");
        }
        result[index] = (char)code;
    }
    result[length] = 0;
    return result;
}

void *mutyx_text_split(const char *text, const char *separator) {
    u64 separator_length = s_len(separator);
    if (separator_length == 0) {
        rt_fail("MutyX runtime error MTX4011: text.split does not accept an empty separator");
    }
    u64 text_length = s_len(text);
    void *list = mutyx_list_new(0, 2);  /* kind 2 = text */
    u64 start = 0;
    u64 index = 0;
    while (index + separator_length <= text_length) {
        u64 offset = 0;
        while (offset < separator_length &&
               text[index + offset] == separator[offset]) {
            offset++;
        }
        if (offset == separator_length) {
            mutyx_list_push(
                list, (i64)(u64)text_copy(text + start, index - start)
            );
            index += separator_length;
            start = index;
        } else {
            index++;
        }
    }
    mutyx_list_push(list, (i64)(u64)text_copy(text + start, text_length - start));
    return list;
}

char *mutyx_list_join(const void *handle, const char *separator) {
    const mutyx_list *list = (const mutyx_list *)handle;
    u64 separator_length = s_len(separator);
    u64 total = 1;  /* terminator */
    for (i64 index = 0; index < list->length; index++) {
        total += s_len((const char *)(u64)list->items[index]);
        if (index > 0) total += separator_length;
    }
    char *result = (char *)mutyx_alloc(total);
    u64 position = 0;
    for (i64 index = 0; index < list->length; index++) {
        if (index > 0) {
            for (u64 offset = 0; offset < separator_length; offset++) {
                result[position++] = separator[offset];
            }
        }
        const char *item = (const char *)(u64)list->items[index];
        for (u64 offset = 0; item[offset] != 0; offset++) {
            result[position++] = item[offset];
        }
    }
    result[position] = 0;
    return result;
}

/* Text elements print quoted and escaped, like the VM's display of a list. */
static u64 text_escaped_length(const char *text) {
    u64 length = 2;
    for (u64 index = 0; text[index] != 0; index++) {
        char character = text[index];
        length += (character == '\\' || character == '"' || character == '\n')
                      ? 2
                      : 1;
    }
    return length;
}

static u64 text_escape(const char *text, char *out) {
    u64 position = 0;
    out[position++] = '"';
    for (u64 index = 0; text[index] != 0; index++) {
        char character = text[index];
        if (character == '\\') {
            out[position++] = '\\';
            out[position++] = '\\';
        } else if (character == '"') {
            out[position++] = '\\';
            out[position++] = '"';
        } else if (character == '\n') {
            out[position++] = '\\';
            out[position++] = 'n';
        } else {
            out[position++] = character;
        }
    }
    out[position++] = '"';
    return position;
}

static u64 element_render(i64 kind, i64 value, char *out) {
    if (kind == 2) return text_escape((const char *)(u64)value, out);
    if (kind == 3) {
        if (value != 0) {
            out[0] = 't'; out[1] = 'r'; out[2] = 'u'; out[3] = 'e';
            return 4;
        }
        out[0] = 'f'; out[1] = 'a'; out[2] = 'l'; out[3] = 's'; out[4] = 'e';
        return 5;
    }
    if (kind == 1) {
        union { u64 bits; double number; } cast;
        cast.bits = (u64)value;
        return (u64)fmt_f64(cast.number, out);
    }
    return (u64)fmt_i64(value, out);
}

static u64 element_size(i64 kind, i64 value) {
    char scratch[64];
    if (kind == 2) return text_escaped_length((const char *)(u64)value);
    return element_render(kind, value, scratch);
}

void mutyx_print_list(const void *handle) {
    const mutyx_list *list = (const mutyx_list *)handle;
    char scratch[64];
    rt_write("[", 1);
    for (i64 index = 0; index < list->length; index++) {
        if (index > 0) rt_write(", ", 2);
        u64 size = element_size(list->kind, list->items[index]);
        if (size <= sizeof scratch) {
            rt_write(
                scratch,
                element_render(list->kind, list->items[index], scratch)
            );
        } else {
            char *buffer = (char *)mutyx_alloc(size);
            rt_write(
                buffer,
                element_render(list->kind, list->items[index], buffer)
            );
        }
    }
    rt_write("]\n", 2);
}

char *mutyx_list_to_text(const void *handle) {
    const mutyx_list *list = (const mutyx_list *)handle;
    u64 total = 2;
    for (i64 index = 0; index < list->length; index++) {
        total += element_size(list->kind, list->items[index]);
        if (index > 0) total += 2;
    }
    char *result = (char *)mutyx_alloc(total + 1);
    u64 position = 0;
    result[position++] = '[';
    for (i64 index = 0; index < list->length; index++) {
        if (index > 0) {
            result[position++] = ',';
            result[position++] = ' ';
        }
        position += element_render(
            list->kind, list->items[index], result + position
        );
    }
    result[position++] = ']';
    result[position] = 0;
    return result;
}

/* ------------------------------------------------------------------ */
/* Files                                                               */
/* ------------------------------------------------------------------ */
/* Read in chunks and grow by doubling: no size query syscall is needed, so
   the same code works on every target.  The 8 MiB limit matches managed
   mode's filesystem.read_bytes. */
#define MUTYX_FILE_LIMIT (@READ_BYTES_LIMIT@u)

i32 mutyx_file_exists(const char *path) { return os_file_exists(path); }

void *mutyx_read_bytes(const char *path) {
    i64 handle = os_open(path);
    if (handle < 0) {
        rt_fail_path("MutyX runtime error MTX4006: Cannot open file: ", path);
    }
    u64 capacity = 65536;
    u64 total = 0;
    char *buffer = (char *)mutyx_alloc(capacity);
    for (;;) {
        if (total == capacity) {
            char *grown = (char *)mutyx_alloc(capacity * 2);
            for (u64 index = 0; index < total; index++) {
                grown[index] = buffer[index];
            }
            buffer = grown;
            capacity *= 2;
        }
        i64 read_bytes = os_read_handle(handle, buffer + total,
                                        (i64)(capacity - total));
        if (read_bytes <= 0) break;
        total += (u64)read_bytes;
        if (total > (u64)MUTYX_FILE_LIMIT) {
            os_close(handle);
            rt_fail("MutyX runtime error MTX4006: File is larger than the read limit");
        }
    }
    os_close(handle);
    mutyx_list *list = (mutyx_list *)mutyx_list_new((i64)total, 0);
    for (u64 index = 0; index < total; index++) {
        list->items[index] = (i64)(u8)buffer[index];
    }
    return list;
}


/* ------------------------------------------------------------------ */
/* Video: ANSI truecolour frame                                        */
/* ------------------------------------------------------------------ */
static void write_number(i64 value) {
    char buffer[24];
    i32 length = fmt_i64(value, buffer);
    rt_write(buffer, (u64)length);
}

void mutyx_blit(const void *handle, i64 width, i64 height) {
    const mutyx_list *list = (const mutyx_list *)handle;
    if (width <= 0 || height <= 0 || width * height > list->length) {
        rt_fail("MutyX runtime error MTX4011: blit frame is too small");
    }
    rt_write("\x1b[H", 3);
    for (i64 y = 0; y < height; y++) {
        i64 previous = -1;
        for (i64 x = 0; x < width; x++) {
            i64 colour = list->items[y * width + x];
            if (colour != previous) {
                rt_write("\x1b[48;2;", 7);
                write_number((colour >> 16) & 255);
                rt_write(";", 1);
                write_number((colour >> 8) & 255);
                rt_write(";", 1);
                write_number(colour & 255);
                rt_write("m", 1);
                previous = colour;
            }
            rt_write("  ", 2);
        }
        rt_write("\x1b[0m\n", 5);
    }
}

/* Character-cell frame: pack(style) per cell, written with no Text allocated.
   The GUI toolkit uses this for every frame, so a native GUI loop allocates
   nothing per frame at all. */
void mutyx_blit_cells(const void *codes_handle, const void *styles_handle,
                      i64 width, i64 height) {
    const mutyx_list *codes = (const mutyx_list *)codes_handle;
    const mutyx_list *styles = (const mutyx_list *)styles_handle;
    if (width <= 0 || height <= 0 || width * height > codes->length ||
        width * height > styles->length) {
        rt_fail("MutyX runtime error MTX4011: blit_cells frame is too small");
    }
    rt_write("\x1b[H", 3);
    for (i64 y = 0; y < height; y++) {
        i64 previous = -1;
        for (i64 x = 0; x < width; x++) {
            i64 at = y * width + x;
            i64 style = styles->items[at];
            if (style != previous) {
                rt_write("\x1b[38;5;", 7);
                write_number((style / 256) % 256);
                rt_write(";48;5;", 6);
                write_number(style % 256);
                rt_write("m", 1);
                previous = style;
            }
            /* A cell is a Unicode code point, written as UTF-8 so the toolkit
               can use rounded corners and rules. */
            i64 code = codes->items[at];
            char cell[4];
            u64 cell_length = 0;
            if (code >= 1 && code <= 0x7F) {
                cell[0] = (char)code;
                cell_length = 1;
            } else if (code >= 0x80 && code <= 0x7FF) {
                cell[0] = (char)(0xC0 | (code >> 6));
                cell[1] = (char)(0x80 | (code & 0x3F));
                cell_length = 2;
            } else if (code >= 0x800 && code <= 0xFFFF) {
                cell[0] = (char)(0xE0 | (code >> 12));
                cell[1] = (char)(0x80 | ((code >> 6) & 0x3F));
                cell[2] = (char)(0x80 | (code & 0x3F));
                cell_length = 3;
            } else if (code >= 0x10000 && code <= 0x10FFFF) {
                cell[0] = (char)(0xF0 | (code >> 18));
                cell[1] = (char)(0x80 | ((code >> 12) & 0x3F));
                cell[2] = (char)(0x80 | ((code >> 6) & 0x3F));
                cell[3] = (char)(0x80 | (code & 0x3F));
                cell_length = 4;
            } else {
                cell[0] = '?';
                cell_length = 1;
            }
            rt_write(cell, cell_length);
        }
        rt_write("\x1b[0m\n", 5);
    }
}

/* ------------------------------------------------------------------ */
/* Structures                                                          */
/* ------------------------------------------------------------------ */
/* A structure is one arena block of i64 field slots, laid out in        */
/* declaration order; the compiler knows every offset statically.        */
void *mutyx_struct_new(i64 fields) {
    i64 count = fields > 0 ? fields : 1;
    i64 *object = (i64 *)mutyx_alloc((u64)count * sizeof(i64));
    for (i64 index = 0; index < fields; index++) object[index] = 0;
    return object;
}

/* ------------------------------------------------------------------ */
/* Entry point                                                         */
/* ------------------------------------------------------------------ */
/* ------------------------------------------------------------------ */
/* Network: blocking TCP sockets                                       */
/* ------------------------------------------------------------------ */
/* Handles are MutyX numbers, not descriptors: a closed handle fails with
   MTX4006 instead of reaching another socket, exactly like managed mode. The
   table is fixed at 64 slots because the runtime has no allocator; managed mode
   has no such limit, and a program that opens more than 64 sockets at once is
   the one place the two modes disagree (it fails natively, loudly). */

#define MUTYX_NET_SLOTS 64
#define MUTYX_AF_INET 2
#define MUTYX_SOCK_STREAM 1

#if defined(__FreeBSD__)
#define MUTYX_NET_SOCKET 97
#define MUTYX_NET_CONNECT 98
#define MUTYX_NET_ACCEPT 30
#define MUTYX_NET_SENDTO 133
#define MUTYX_NET_RECVFROM 27
#define MUTYX_NET_BIND 104
#define MUTYX_NET_LISTEN 106
#define MUTYX_NET_GETSOCKNAME 140
#define MUTYX_NET_GETPEERNAME 141
#else
#define MUTYX_NET_SOCKET 41
#define MUTYX_NET_CONNECT 42
#define MUTYX_NET_ACCEPT 43
#define MUTYX_NET_SENDTO 44
#define MUTYX_NET_RECVFROM 45
#define MUTYX_NET_BIND 49
#define MUTYX_NET_LISTEN 50
#define MUTYX_NET_GETSOCKNAME 51
#define MUTYX_NET_GETPEERNAME 52
#endif

/* The wire layout of struct sockaddr_in: family, big-endian port, four address
   bytes, then eight unused bytes. Both platforms agree on it. */
typedef struct {
    unsigned short family;
    unsigned short port;
    unsigned char address[4];
    unsigned char padding[8];
} net_address;

typedef struct {
    i64 handle;
    i64 descriptor;
    i64 listening;
    unsigned char peer[4];
    i64 peer_port;
} net_slot;

static net_slot net_slots[MUTYX_NET_SLOTS];
static i64 net_next_handle = 1;

#if defined(_WIN32)
__declspec(dllimport) i32 __stdcall WSAStartup(unsigned short version,
                                               void *data);
__declspec(dllimport) unsigned long long __stdcall socket(i32 family, i32 type,
                                                          i32 protocol);
__declspec(dllimport) i32 __stdcall setsockopt(unsigned long long handle,
                                               i32 level, i32 name,
                                               const char *value, i32 length);
__declspec(dllimport) i32 __stdcall bind(unsigned long long handle,
                                         const void *name, i32 length);
__declspec(dllimport) i32 __stdcall listen(unsigned long long handle,
                                           i32 backlog);
__declspec(dllimport) unsigned long long __stdcall accept(unsigned long long handle,
                                                          void *name,
                                                          i32 *length);
__declspec(dllimport) i32 __stdcall connect(unsigned long long handle,
                                            const void *name, i32 length);
__declspec(dllimport) i32 __stdcall send(unsigned long long handle,
                                         const char *buffer, i32 length,
                                         i32 flags);
__declspec(dllimport) i32 __stdcall recv(unsigned long long handle,
                                         char *buffer, i32 length, i32 flags);
__declspec(dllimport) i32 __stdcall closesocket(unsigned long long handle);
__declspec(dllimport) i32 __stdcall getsockname(unsigned long long handle,
                                                void *name, i32 *length);
__declspec(dllimport) i32 __stdcall getpeername(unsigned long long handle,
                                                void *name, i32 *length);

static void net_startup(void) {
    static i32 started = 0;
    if (started) return;
    char data[400];
    WSAStartup(0x0202, data);
    started = 1;
}
#else
/* Six arguments on x86_64: rdi, rsi, rdx, r10, r8, r9. */
static i64 os_syscall6(i64 number, i64 a, i64 b, i64 c, i64 d, i64 e, i64 f) {
    i64 result;
    register i64 r10 __asm__("r10") = d;
    register i64 r8 __asm__("r8") = e;
    register i64 r9 __asm__("r9") = f;
    __asm__ volatile("syscall"
                     : "=a"(result)
                     : "a"(number), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8),
                       "r"(r9)
                     : "rcx", "r11", "memory");
    return result;
}

static void net_startup(void) {}
#endif

static i64 net_open(void) {
    net_startup();
#if defined(_WIN32)
    unsigned long long descriptor = socket(MUTYX_AF_INET, MUTYX_SOCK_STREAM, 0);
    if (descriptor == (unsigned long long)-1) return -1;
    return (i64)descriptor;
#else
    return os_syscall3(MUTYX_NET_SOCKET, MUTYX_AF_INET, MUTYX_SOCK_STREAM, 0);
#endif
}

/* Rebinding a port right after a close is legal in managed mode, so it is here
   too; without this the second run of a server on the same port can fail. */
static void net_reuse(i64 descriptor) {
#if defined(_WIN32)
    i32 enabled = 1;
    setsockopt((unsigned long long)descriptor, 0xffff, 0x0004,
               (const char *)&enabled, 4);
#else
    /* setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &enabled, 4): six arguments. */
    i32 enabled = 1;
    os_syscall6(54, descriptor, 1, 2, (i64)&enabled, 4, 0);
#endif
}

static i32 net_bind(i64 descriptor, net_address *address) {
#if defined(_WIN32)
    return bind((unsigned long long)descriptor, address, 16) == 0 ? 0 : -1;
#else
    i64 result = os_syscall3(MUTYX_NET_BIND, descriptor, (i64)address, 16);
    return result < 0 ? -1 : 0;
#endif
}

static i32 net_listen(i64 descriptor, i32 backlog) {
#if defined(_WIN32)
    return listen((unsigned long long)descriptor, backlog) == 0 ? 0 : -1;
#else
    i64 result = os_syscall3(MUTYX_NET_LISTEN, descriptor, backlog, 0);
    return result < 0 ? -1 : 0;
#endif
}

static i64 net_accept(i64 descriptor, net_address *address, i32 *length) {
#if defined(_WIN32)
    unsigned long long connection =
        accept((unsigned long long)descriptor, address, length);
    if (connection == (unsigned long long)-1) return -1;
    return (i64)connection;
#else
    /* accept4 is Linux-only; plain accept takes (fd, addr, &len). */
    *length = 16;
    i64 result = os_syscall3(MUTYX_NET_ACCEPT, descriptor, (i64)address,
                             (i64)length);
    return result;
#endif
}

static i32 net_connect(i64 descriptor, net_address *address) {
#if defined(_WIN32)
    return connect((unsigned long long)descriptor, address, 16) == 0 ? 0 : -1;
#else
    i64 result = os_syscall3(MUTYX_NET_CONNECT, descriptor, (i64)address, 16);
    return result < 0 ? -1 : 0;
#endif
}

static i64 net_write(i64 descriptor, const char *buffer, i64 length) {
#if defined(_WIN32)
    return (i64)send((unsigned long long)descriptor, buffer, (i32)length, 0);
#else
    return os_syscall6(MUTYX_NET_SENDTO, descriptor, (i64)buffer, length, 0, 0,
                       0);
#endif
}

static i64 net_read(i64 descriptor, char *buffer, i64 length) {
#if defined(_WIN32)
    return (i64)recv((unsigned long long)descriptor, buffer, (i32)length, 0);
#else
    return os_syscall6(MUTYX_NET_RECVFROM, descriptor, (i64)buffer, length, 0, 0,
                       0);
#endif
}

static void net_close_descriptor(i64 descriptor) {
#if defined(_WIN32)
    closesocket((unsigned long long)descriptor);
#else
    os_close(descriptor);
#endif
}

static i32 net_name(i64 descriptor, net_address *address, i64 number) {
    i32 length = 16;
#if defined(_WIN32)
    if (number == MUTYX_NET_GETPEERNAME) {
        return getpeername((unsigned long long)descriptor, address, &length) == 0
                   ? 0
                   : -1;
    }
    return getsockname((unsigned long long)descriptor, address, &length) == 0
               ? 0
               : -1;
#else
    i64 result = os_syscall3(number, descriptor, (i64)address, (i64)&length);
    return result < 0 ? -1 : 0;
#endif
}

static unsigned short net_port_to_wire(i64 port) {
    return (unsigned short)(((port & 0xff) << 8) | ((port >> 8) & 0xff));
}

static i64 net_port_from_wire(unsigned short port) {
    return (i64)(((port & 0xff) << 8) | ((port >> 8) & 0xff));
}

static void net_address_fill(net_address *target, const unsigned char *bytes,
                             i64 port) {
    target->family = MUTYX_AF_INET;
    target->port = net_port_to_wire(port);
    for (i32 index = 0; index < 4; index++) target->address[index] = bytes[index];
    for (i32 index = 0; index < 8; index++) target->padding[index] = 0;
}

/* Dotted-quad only: the native runtime has no resolver, so a host name is
   refused instead of silently resolving to something else. */
static i32 net_parse_ipv4(const char *text, unsigned char *out) {
    i32 part = 0;
    i32 value = 0;
    i32 digits = 0;
    for (u64 index = 0;; index++) {
        char character = text[index];
        if (character >= '0' && character <= '9') {
            value = value * 10 + (character - '0');
            digits++;
            if (value > 255) return 0;
        } else if (character == '.' || character == 0) {
            if (digits == 0) return 0;
            out[part] = (unsigned char)value;
            part++;
            value = 0;
            digits = 0;
            if (character == 0) break;
            if (part >= 4) return 0;
        } else {
            return 0;
        }
    }
    return part == 4;
}

static net_slot *net_find(i64 handle) {
    for (i32 index = 0; index < MUTYX_NET_SLOTS; index++) {
        if (net_slots[index].handle == handle) return &net_slots[index];
    }
    return MUTYX_NULL;
}

static net_slot *net_reserve(i64 descriptor, i64 listening) {
    for (i32 index = 0; index < MUTYX_NET_SLOTS; index++) {
        if (net_slots[index].handle == 0) {
            net_slots[index].handle = net_next_handle;
            net_next_handle++;
            net_slots[index].descriptor = descriptor;
            net_slots[index].listening = listening;
            net_slots[index].peer[0] = 0;
            net_slots[index].peer[1] = 0;
            net_slots[index].peer[2] = 0;
            net_slots[index].peer[3] = 0;
            net_slots[index].peer_port = 0;
            return &net_slots[index];
        }
    }
    net_close_descriptor(descriptor);
    rt_fail("MutyX runtime error MTX4006: out of socket handles (64 in native mode)");
    return MUTYX_NULL;
}

static net_slot *net_require(i64 handle, const char *what) {
    net_slot *slot = net_find(handle);
    if (slot == MUTYX_NULL) {
        rt_fail(what);
    }
    return slot;
}

i64 mutyx_net_listen(i64 port, i64 public_interface) {
    if (port < 0 || port > 65535) {
        rt_fail("MutyX runtime error MTX4006: networking.listen needs a port in 0..65535");
    }
    i64 descriptor = net_open();
    if (descriptor < 0) {
        rt_fail("MutyX runtime error MTX4006: networking.listen could not create a socket");
    }
    net_reuse(descriptor);
    unsigned char bytes[4];
    bytes[0] = public_interface ? 0 : 127;
    bytes[1] = 0;
    bytes[2] = 0;
    bytes[3] = public_interface ? 0 : 1;
    net_address address;
    net_address_fill(&address, bytes, port);
    if (net_bind(descriptor, &address) != 0) {
        net_close_descriptor(descriptor);
        rt_fail("MutyX runtime error MTX4006: networking.listen could not bind the port");
    }
    if (net_listen(descriptor, 16) != 0) {
        net_close_descriptor(descriptor);
        rt_fail("MutyX runtime error MTX4006: networking.listen could not listen");
    }
    net_slot *slot = net_reserve(descriptor, 1);
    return slot->handle;
}

i64 mutyx_net_port(i64 handle) {
    net_slot *slot = net_require(
        handle, "MutyX runtime error MTX4006: networking.port got a handle that is not open");
    net_address address;
    if (net_name(slot->descriptor, &address, MUTYX_NET_GETSOCKNAME) != 0) {
        rt_fail("MutyX runtime error MTX4006: networking.port could not read the port");
    }
    return net_port_from_wire(address.port);
}

i64 mutyx_net_accept(i64 handle) {
    net_slot *slot = net_require(
        handle, "MutyX runtime error MTX4006: networking.accept got a handle that is not open");
    if (!slot->listening) {
        rt_fail("MutyX runtime error MTX4006: networking.accept needs a listening socket");
    }
    net_address address;
    i32 length = 16;
    i64 descriptor = net_accept(slot->descriptor, &address, &length);
    if (descriptor < 0) {
        rt_fail("MutyX runtime error MTX4006: networking.accept failed");
    }
    net_slot *connection = net_reserve(descriptor, 0);
    for (i32 index = 0; index < 4; index++) {
        connection->peer[index] = address.address[index];
    }
    connection->peer_port = net_port_from_wire(address.port);
    return connection->handle;
}

i64 mutyx_net_connect(const char *host, i64 port) {
    if (port < 0 || port > 65535) {
        rt_fail("MutyX runtime error MTX4006: networking.connect needs a port in 0..65535");
    }
    unsigned char bytes[4];
    if (!net_parse_ipv4(host, bytes)) {
        rt_fail("MutyX runtime error MTX4006: networking.connect accepts IPv4 addresses only in native mode");
    }
    i64 descriptor = net_open();
    if (descriptor < 0) {
        rt_fail("MutyX runtime error MTX4006: networking.connect could not create a socket");
    }
    net_address address;
    net_address_fill(&address, bytes, port);
    if (net_connect(descriptor, &address) != 0) {
        net_close_descriptor(descriptor);
        rt_fail("MutyX runtime error MTX4006: networking.connect failed");
    }
    net_slot *slot = net_reserve(descriptor, 0);
    for (i32 index = 0; index < 4; index++) slot->peer[index] = bytes[index];
    slot->peer_port = port;
    return slot->handle;
}

i64 mutyx_net_send(i64 handle, const char *text) {
    net_slot *slot = net_require(
        handle, "MutyX runtime error MTX4006: networking.send got a handle that is not open");
    u64 length = s_len(text);
    /* Managed mode uses sendall, so a short write is retried here too: a send
       of a few hundred kilobytes really does come back partial. */
    i64 total = 0;
    while (total < (i64)length) {
        i64 chunk = net_write(slot->descriptor, text + total, (i64)length - total);
        if (chunk <= 0) {
            rt_fail("MutyX runtime error MTX4006: networking.send failed");
        }
        total = total + chunk;
    }
    return total;
}

char *mutyx_net_recv(i64 handle, i64 limit) {
    net_slot *slot = net_require(
        handle, "MutyX runtime error MTX4006: networking.recv got a handle that is not open");
    if (limit <= 0) {
        rt_fail("MutyX runtime error MTX4006: networking.recv needs a positive limit");
    }
    if (slot->listening) {
        rt_fail("MutyX runtime error MTX4006: networking.recv needs a connected socket");
    }
    char *buffer = (char *)mutyx_alloc((u64)limit + 1);
    i64 got = net_read(slot->descriptor, buffer, limit);
    if (got < 0) {
        rt_fail("MutyX runtime error MTX4006: networking.recv failed");
    }
    buffer[got] = 0;
    return buffer;
}

/* Any non-negative value: ports reach 65535, so three digits were not enough. */
static void net_write_digits(i64 value, char *buffer, i32 *at) {
    char digits[12];
    i32 count = 0;
    if (value < 0) value = 0;
    for (;;) {
        digits[count] = (char)('0' + (value % 10));
        count++;
        value = value / 10;
        if (value == 0) break;
    }
    for (i32 index = count - 1; index >= 0; index--) {
        buffer[*at] = digits[index];
        (*at)++;
    }
}

char *mutyx_net_address(i64 handle) {
    net_slot *slot = net_require(
        handle, "MutyX runtime error MTX4006: networking.address got a handle that is not open");
    if (slot->listening) return text_copy("", 0);
    char buffer[24];
    i32 at = 0;
    for (i32 index = 0; index < 4; index++) {
        net_write_digits((i64)slot->peer[index], buffer, &at);
        if (index < 3) {
            buffer[at] = '.';
            at++;
        }
    }
    buffer[at] = ':';
    at++;
    net_write_digits(slot->peer_port, buffer, &at);
    return text_copy(buffer, (u64)at);
}

void mutyx_net_close(i64 handle) {
    net_slot *slot = net_require(
        handle, "MutyX runtime error MTX4006: networking.close got a handle that is not open");
    net_close_descriptor(slot->descriptor);
    slot->handle = 0;
    slot->descriptor = -1;
    slot->listening = 0;
}

/* ------------------------------------------------------------------ */
/* GUI: a real window, drawn with GDI                                  */
/* ------------------------------------------------------------------ */
/* `window.open` creates an operating-system window with a 32-bit DIB  */
/* back buffer; every drawing call paints into that buffer and         */
/* `window.present` blits it.  The terminal is never involved.         */
/*                                                                     */
/* Windows only: the ELF targets have no windowing layer, so           */
/* `window.open` panics with MTX4006 there instead of pretending.      */
/* Managed mode uses tkinter and answers the same calls with the same  */
/* geometry, because both measure text with Segoe UI through GDI.      */
/*                                                                     */
/* Two headless modes keep the GUI testable without a screen:          */
/* `MUTYX_WINDOW_RECORD=1` (or any `MUTYX_WINDOW_KEYS` script) prints  */
/* one line per drawing call so both back ends can be compared, and     */
/* `MUTYX_WINDOW_SNAPSHOT=frame.bmp` writes the frame to a bitmap.      */
/*                                                                     */
/* Frames are drawn at device resolution: the process declares         */
/* per-monitor DPI awareness and every coordinate goes through         */
/* `gui_scaled`, so a 150% display shows the same layout in 1.5x the   */
/* pixels instead of a bitmap-stretched 100% frame (the stretch is     */
/* what made the first screenshots look blocky).  Rounded shapes are   */
/* rasterised here with a one-pixel coverage ramp, because GDI's       */
/* `RoundRect` is aliased: a 14-pixel radius came out as a staircase.  */
/* `MUTYX_WINDOW_DPI=144` forces the scale, to test a scaled display   */
/* on a 100% one.                                                      */

#define MUTYX_GUI_MAX_SIZE 4096
#define MUTYX_GUI_EVENTS 64
#define MUTYX_GUI_CLICK 0x2000u
#define MUTYX_GUI_RELEASE 0x2001u

static i32 gui_open = 0;
static i32 gui_frameless = 0;
static i32 gui_opacity = 100;
static i32 gui_corner_radius = 0;
static u32 gui_corner_colour = 0;
static i32 gui_closed = 0;
static i32 gui_visible = 0;
static i32 gui_recording = 0;
static i32 gui_width = 0;
static i32 gui_height = 0;
static i32 gui_frame = 0;
static i32 gui_header = 0;
static i32 gui_mouse_x = 0;
static i32 gui_mouse_y = 0;
static i32 gui_scale = 1000;
static i32 gui_pixel_width = 0;
static i32 gui_pixel_height = 0;
static u32 gui_event_codes[MUTYX_GUI_EVENTS];
static i32 gui_event_head = 0;
static i32 gui_event_count = 0;
static char gui_snapshot[260];
static i32 gui_snapshot_wanted = 0;
static char gui_script[512];
static i32 gui_script_length = 0;
static i32 gui_script_at = 0;
static char gui_mouse_script[512];
static i32 gui_mouse_length = 0;
static i32 gui_mouse_at = 0;

static void gui_push_event(u32 code) {
    if (gui_event_count >= MUTYX_GUI_EVENTS) return;
    gui_event_codes[(gui_event_head + gui_event_count) % MUTYX_GUI_EVENTS] = code;
    gui_event_count++;
}

static u32 gui_pull_event(void) {
    u32 code;
    if (gui_event_count <= 0) return 0;
    code = gui_event_codes[gui_event_head];
    gui_event_head = (gui_event_head + 1) % MUTYX_GUI_EVENTS;
    gui_event_count--;
    return code;
}

/* One event name, allocated in the arena so two Texts never alias. */
static char *gui_event_text(u32 code) {
    if (code == MUTYX_GUI_CLICK) return text_copy("click", 5);
    if (code == MUTYX_GUI_RELEASE) return text_copy("release", 7);
    if (code >= 0x41u && code <= 0x5Au) {
        char letter[1];
        letter[0] = (char)(code + 32u);
        return text_copy(letter, 1);
    }
    if (code >= 0x30u && code <= 0x39u) {
        char digit[1];
        digit[0] = (char)code;
        return text_copy(digit, 1);
    }
    if (code == 0x08u) return text_copy("backspace", 9);
    if (code == 0x09u) return text_copy("tab", 3);
    if (code == 0x0Du) return text_copy("enter", 5);
    if (code == 0x1Bu) return text_copy("escape", 6);
    if (code == 0x20u) return text_copy("space", 5);
    if (code == 0x2Eu) return text_copy("delete", 6);
    if (code == 0x25u) return text_copy("left", 4);
    if (code == 0x26u) return text_copy("up", 2);
    if (code == 0x27u) return text_copy("right", 5);
    if (code == 0x28u) return text_copy("down", 4);
    return text_copy("", 0);
}

/* -- recording ------------------------------------------------------- */

static void gui_header_line(void) {
    if (!gui_recording || gui_header) return;
    rt_text("FRAME ");
    write_number((i64)gui_frame + 1);
    rt_write(" ", 1);
    write_number((i64)gui_width);
    rt_write("x", 1);
    write_number((i64)gui_height);
    rt_write("\n", 1);
    gui_header = 1;
}

static void gui_hex(const char *prefix, i64 colour) {
    const char *digits = "0123456789ABCDEF";
    u32 value = (u32)colour & 0xFFFFFFu;
    char out[7];
    gui_header_line();
    rt_text(prefix);
    out[0] = '#';
    for (i32 index = 0; index < 6; index++) {
        out[index + 1] = digits[(value >> (20 - index * 4)) & 0xFu];
    }
    rt_write(out, 7);
}

static void gui_op_number(const char *name, i64 a, i64 b, i64 c, i64 d, i64 e,
                          i64 f, i32 numbers) {
    gui_header_line();
    rt_text(name);
    rt_write(" ", 1);
    write_number(a);
    if (numbers > 1) { rt_write(" ", 1); write_number(b); }
    if (numbers > 2) { rt_write(" ", 1); write_number(c); }
    if (numbers > 3) { rt_write(" ", 1); write_number(d); }
    if (numbers > 4) { rt_write(" ", 1); write_number(e); }
    if (numbers > 5) { rt_write(" ", 1); write_number(f); }
    rt_write(" ", 1);
}

#if defined(_WIN32)
/* --- Win32 declarations: the runtime includes no headers ------------ */

typedef struct {
    u32 style;
    void *window_proc;
    i32 class_extra;
    i32 window_extra;
    void *instance;
    void *icon;
    void *cursor;
    void *background;
    const char *menu;
    const char *class_name;
} gui_window_class;

typedef struct {
    void *window;
    u32 message;
    u64 w_param;
    i64 l_param;
    u32 time;
    i32 x;
    i32 y;
} gui_message;

typedef struct {
    u32 size;
    i32 width;
    i32 height;
    unsigned short planes;
    unsigned short bits;
    u32 compression;
    u32 image_size;
    i32 x_pels;
    i32 y_pels;
    u32 used;
    u32 important;
} gui_bitmap_header;

typedef struct {
    gui_bitmap_header header;
    u32 colours[3];
} gui_bitmap_info;

typedef struct {
    i32 left;
    i32 top;
    i32 right;
    i32 bottom;
} gui_rect;

typedef struct {
    i32 width;
    i32 height;
} gui_size;

__declspec(dllimport) void *__stdcall GetModuleHandleA(const char *name);
__declspec(dllimport) unsigned short __stdcall RegisterClassA(
    const gui_window_class *cls);
__declspec(dllimport) void *__stdcall CreateWindowExA(
    u32 ex_style, const char *class_name, const char *title, u32 style,
    i32 x, i32 y, i32 width, i32 height, void *parent, void *menu,
    void *instance, void *param);
__declspec(dllimport) i64 __stdcall DefWindowProcA(void *window, u32 message,
                                                  u64 w_param, i64 l_param);
__declspec(dllimport) i32 __stdcall DestroyWindow(void *window);
__declspec(dllimport) i32 __stdcall ShowWindow(void *window, i32 command);
__declspec(dllimport) i32 __stdcall UpdateWindow(void *window);
__declspec(dllimport) i32 __stdcall PeekMessageA(gui_message *message,
                                                void *window, u32 first,
                                                u32 last, u32 remove);
__declspec(dllimport) i32 __stdcall TranslateMessage(const gui_message *message);
__declspec(dllimport) i64 __stdcall DispatchMessageA(const gui_message *message);
__declspec(dllimport) void __stdcall PostQuitMessage(i32 code);
__declspec(dllimport) void *__stdcall GetDC(void *window);
__declspec(dllimport) i32 __stdcall ReleaseDC(void *window, void *dc);
__declspec(dllimport) void *__stdcall BeginPaint(void *window, void *paint);
__declspec(dllimport) i32 __stdcall EndPaint(void *window, const void *paint);
__declspec(dllimport) void *__stdcall LoadCursorA(void *instance,
                                                 const char *name);
__declspec(dllimport) i32 __stdcall AdjustWindowRect(gui_rect *rect, u32 style,
                                                     i32 menu);
__declspec(dllimport) i32 __stdcall SetProcessDPIAware(void);
__declspec(dllimport) u32 __stdcall GetDpiForSystem(void);
__declspec(dllimport) u32 __stdcall GetDpiForWindow(void *window);
__declspec(dllimport) void *__stdcall GetProcAddress(void *module,
                                                     const char *name);
__declspec(dllimport) i32 __stdcall SetWindowPos(void *window, void *after,
                                                 i32 x, i32 y, i32 width,
                                                 i32 height, u32 flags);
__declspec(dllimport) void *__stdcall CreateRoundRectRgn(i32 left, i32 top,
                                                         i32 right,
                                                         i32 bottom,
                                                         i32 width,
                                                         i32 height);
__declspec(dllimport) i32 __stdcall SetWindowRgn(void *window, void *region,
                                                 i32 redraw);
__declspec(dllimport) i32 __stdcall SetLayeredWindowAttributes(
    void *window, u32 key, unsigned char alpha, u32 flags);
__declspec(dllimport) i32 __stdcall ReleaseCapture(void);
__declspec(dllimport) i64 __stdcall SendMessageA(void *window, u32 message,
                                                 u64 w_param, i64 l_param);

__declspec(dllimport) void *__stdcall CreateCompatibleDC(void *dc);
__declspec(dllimport) void *__stdcall CreateDIBSection(void *dc,
                                                       const gui_bitmap_info *info,
                                                       u32 usage, void **bits,
                                                       void *section, u32 offset);
__declspec(dllimport) void *__stdcall SelectObject(void *dc, void *object);
__declspec(dllimport) i32 __stdcall DeleteObject(void *object);
__declspec(dllimport) i32 __stdcall DeleteDC(void *dc);
__declspec(dllimport) void *__stdcall CreateSolidBrush(u32 colour);
__declspec(dllimport) void *__stdcall CreatePen(i32 style, i32 width,
                                                u32 colour);
__declspec(dllimport) i32 __stdcall FillRect(void *dc, const gui_rect *rect,
                                             void *brush);
__declspec(dllimport) i32 __stdcall RoundRect(void *dc, i32 left, i32 top,
                                              i32 right, i32 bottom,
                                              i32 width, i32 height);
__declspec(dllimport) u32 __stdcall SetTextColor(void *dc, u32 colour);
__declspec(dllimport) i32 __stdcall SetBkMode(void *dc, i32 mode);
__declspec(dllimport) void *__stdcall CreateFontA(
    i32 height, i32 width, i32 escape, i32 orientation, i32 weight,
    u32 italic, u32 underline, u32 strike, u32 charset, u32 precision,
    u32 clip, u32 quality, u32 pitch, const char *face);
__declspec(dllimport) i32 __stdcall TextOutA(void *dc, i32 x, i32 y,
                                             const char *value, i32 length);
__declspec(dllimport) i32 __stdcall GetTextExtentPoint32A(void *dc,
                                                          const char *value,
                                                          i32 length,
                                                          gui_size *size);
__declspec(dllimport) i32 __stdcall BitBlt(void *dest, i32 x, i32 y, i32 width,
                                           i32 height, void *source,
                                           i32 source_x, i32 source_y,
                                           u32 operation);
__declspec(dllimport) i32 __stdcall MoveToEx(void *dc, i32 x, i32 y, void *point);
__declspec(dllimport) i32 __stdcall LineTo(void *dc, i32 x, i32 y);
__declspec(dllimport) void *__stdcall GetStockObject(i32 object);

#define MUTYX_NULL_PEN 8
#define MUTYX_HOLLOW_BRUSH 5
#define MUTYX_SRCCOPY 0x00CC0020u
#define MUTYX_WS_CAPTION 0x00C00000u
#define MUTYX_WS_SYSMENU 0x00080000u
#define MUTYX_WS_MINIMISE 0x00020000u
#define MUTYX_CS_HREDRAW 0x0002u
#define MUTYX_CS_VREDRAW 0x0001u
#define MUTYX_WS_POPUP 0x80000000u
#define MUTYX_WS_EX_LAYERED 0x00080000u
#define MUTYX_LWA_ALPHA 0x00000002u
#define MUTYX_WM_NCLBUTTONDOWN 0x00A1u
#define MUTYX_HTCAPTION 0x0002u
#define MUTYX_SWP_NOMOVE 0x0002u
#define MUTYX_SWP_NOZORDER 0x0004u
#define MUTYX_SWP_NOACTIVATE 0x0010u

static void *gui_window = MUTYX_NULL;
static void *gui_memory = MUTYX_NULL;
static void *gui_bitmap = MUTYX_NULL;
static void *gui_previous = MUTYX_NULL;
static void *gui_measure = MUTYX_NULL;
static u32 *gui_pixels = MUTYX_NULL;
static i32 gui_class_ready = 0;
static char gui_class_name[] = "MutyXWindowClass";

static u32 gui_brush_colours[24];
static void *gui_brushes[24];
static i32 gui_brush_count = 0;
static u32 gui_pen_colours[24];
static void *gui_pens[24];
static i32 gui_pen_count = 0;
static i32 gui_font_sizes[24];
static i32 gui_font_weights[24];
static void *gui_fonts[24];
static i32 gui_font_count = 0;

static void gui_apply_region(void *window);
static void gui_free_buffer(void);
static void gui_create_buffer(void);
static void gui_set_scale(u32 dpi);

static u32 gui_colourref(i64 colour) {
    u32 value = (u32)colour & 0xFFFFFFu;
    return ((value & 0xFFu) << 16) | (value & 0xFF00u) |
           ((value >> 16) & 0xFFu);
}

static i32 gui_scaled(i64 value) {
    return (i32)((value * (i64)gui_scale + 500) / 1000);
}

/* One number of the pointer script, and the separator after it. */
static i32 gui_mouse_number(void) {
    i32 value = 0;
    while (gui_mouse_at < gui_mouse_length &&
           gui_mouse_script[gui_mouse_at] >= '0' &&
           gui_mouse_script[gui_mouse_at] <= '9') {
        value = value * 10 + (gui_mouse_script[gui_mouse_at] - '0');
        gui_mouse_at++;
    }
    while (gui_mouse_at < gui_mouse_length &&
           (gui_mouse_script[gui_mouse_at] == ',' ||
            gui_mouse_script[gui_mouse_at] == ';' ||
            gui_mouse_script[gui_mouse_at] == ' ')) {
        gui_mouse_at++;
    }
    return value;
}

/* `MUTYX_WINDOW_MOUSE="x,y;x,y"` moves the scripted pointer one step
   per `window.event` call, in layout pixels, so a headless test can
   click, drag and release a window with no screen.  The position is
   stored in device pixels, exactly as `WM_MOUSEMOVE` stores one,
   because `mutyx_window_mouse_x` scales it back down. */
static void gui_advance_mouse(void) {
    i32 x;
    i32 y;
    if (gui_mouse_at >= gui_mouse_length) return;
    while (gui_mouse_at < gui_mouse_length &&
           (gui_mouse_script[gui_mouse_at] == ';' ||
            gui_mouse_script[gui_mouse_at] == ' ')) {
        gui_mouse_at++;
    }
    if (gui_mouse_at >= gui_mouse_length) return;
    x = gui_mouse_number();
    y = gui_mouse_number();
    gui_mouse_x = gui_scaled((i64)x);
    gui_mouse_y = gui_scaled((i64)y);
}

static void *gui_brush(i64 colour) {
    u32 key = (u32)colour & 0xFFFFFFu;
    for (i32 index = 0; index < gui_brush_count; index++) {
        if (gui_brush_colours[index] == key) return gui_brushes[index];
    }
    void *brush = CreateSolidBrush(gui_colourref(colour));
    if (gui_brush_count < 24) {
        gui_brush_colours[gui_brush_count] = key;
        gui_brushes[gui_brush_count] = brush;
        gui_brush_count++;
    }
    return brush;
}

static void *gui_pen(i64 colour) {
    u32 key = (u32)colour & 0xFFFFFFu;
    for (i32 index = 0; index < gui_pen_count; index++) {
        if (gui_pen_colours[index] == key) return gui_pens[index];
    }
    void *pen = CreatePen(0, 1, gui_colourref(colour));
    if (gui_pen_count < 24) {
        gui_pen_colours[gui_pen_count] = key;
        gui_pens[gui_pen_count] = pen;
        gui_pen_count++;
    }
    return pen;
}

static void *gui_font(i64 size, i64 weight) {
    i32 height = gui_scaled(size);
    i32 mass = (i32)weight;
    for (i32 index = 0; index < gui_font_count; index++) {
        if (gui_font_sizes[index] == height && gui_font_weights[index] == mass) {
            return gui_fonts[index];
        }
    }
    void *font = CreateFontA(-height, 0, 0, 0, mass, 0, 0, 0, 1, 0, 0, 5, 0,
                             "Segoe UI");
    if (gui_font_count < 24) {
        gui_font_sizes[gui_font_count] = height;
        gui_font_weights[gui_font_count] = mass;
        gui_fonts[gui_font_count] = font;
        gui_font_count++;
    }
    return font;
}

/* -- the window procedure ------------------------------------------- */

static i64 __stdcall gui_proc(void *window, u32 message, u64 w_param,
                              i64 l_param) {
    switch (message) {
    case 0x0002u: /* WM_DESTROY */
        gui_closed = 1;
        PostQuitMessage(0);
        return 0;
    case 0x0010u: /* WM_CLOSE */
        DestroyWindow(window);
        return 0;
    case 0x0014u: /* WM_ERASEBKGND: the frame is already painted */
        return 1;
    case 0x000Fu: { /* WM_PAINT */
        unsigned char paint[96];
        void *dc = BeginPaint(window, paint);
        if (dc != MUTYX_NULL && gui_memory != MUTYX_NULL) {
            BitBlt(dc, 0, 0, gui_pixel_width, gui_pixel_height, gui_memory, 0, 0,
                   MUTYX_SRCCOPY);
        }
        EndPaint(window, paint);
        return 0;
    }
    case 0x02E0u: { /* WM_DPICHANGED: the window moved to another monitor */
        const gui_rect *wanted = (const gui_rect *)(u64)l_param;
        gui_set_scale((u32)((w_param >> 16) & 0xFFFFu));
        gui_free_buffer();
        gui_create_buffer();
        gui_apply_region(window);
        if (wanted != MUTYX_NULL) {
            SetWindowPos(window, MUTYX_NULL, wanted->left, wanted->top,
                         wanted->right - wanted->left,
                         wanted->bottom - wanted->top,
                         MUTYX_SWP_NOZORDER | MUTYX_SWP_NOACTIVATE);
        }
        return 0;
    }
    case 0x0104u: /* WM_SYSKEYDOWN */
        if ((u32)w_param == 0x73u && (l_param & 0x20000000) != 0) {
            DestroyWindow(window); /* Alt+F4 */
            return 0;
        }
        break;
    case 0x0100u: /* WM_KEYDOWN */
        gui_push_event((u32)w_param);
        return 0;
    case 0x0200u: /* WM_MOUSEMOVE */
        gui_mouse_x = (i32)(short)(l_param & 0xFFFF);
        gui_mouse_y = (i32)(short)((l_param >> 16) & 0xFFFF);
        return 0;
    case 0x0201u: /* WM_LBUTTONDOWN */
        gui_mouse_x = (i32)(short)(l_param & 0xFFFF);
        gui_mouse_y = (i32)(short)((l_param >> 16) & 0xFFFF);
        gui_push_event(MUTYX_GUI_CLICK);
        return 0;
    case 0x0202u: /* WM_LBUTTONUP */
        gui_mouse_x = (i32)(short)(l_param & 0xFFFF);
        gui_mouse_y = (i32)(short)((l_param >> 16) & 0xFFFF);
        gui_push_event(MUTYX_GUI_RELEASE);
        return 0;
    default:
        break;
    }
    return DefWindowProcA(window, message, w_param, l_param);
}

/* -- DPI -------------------------------------------------------------- */

static u32 gui_environment_dpi(void) {
    char buffer[16];
    u32 length;
    u32 dpi = 0;
    length = GetEnvironmentVariableA("MUTYX_WINDOW_DPI", buffer,
                                     sizeof buffer);
    if (length == 0 || length >= sizeof buffer) return 0;
    for (u32 at = 0; at < length; at++) {
        if (buffer[at] < '0' || buffer[at] > '9') return 0;
        dpi = dpi * 10u + (u32)(buffer[at] - '0');
        if (dpi > 960u) return 0;
    }
    if (dpi < 48u) return 0;
    return dpi;
}

/* A DPI-unaware process is bitmap-stretched by the compositor on a    */
/* scaled display, which is exactly what makes a 100% frame look       */
/* blocky.  Per-monitor v2 also lets the frame follow the window to a  */
/* monitor with another DPI instead of being resampled.  Both entry    */
/* points are resolved at run time, so the binary still loads on an    */
/* older Windows than the one that introduced the context.             */
static void gui_declare_dpi_aware(void) {
    static i32 declared = 0;
    void *module;
    void *entry;
    if (declared) return;
    declared = 1;
    module = GetModuleHandleA("user32.dll");
    if (module != MUTYX_NULL) {
        entry = GetProcAddress(module, "SetProcessDpiAwarenessContext");
        if (entry != MUTYX_NULL) {
            i32(__stdcall *awareness)(void *) =
                (i32(__stdcall *)(void *))entry;
            if (awareness((void *)-4)) return; /* PER_MONITOR_AWARE_V2 */
        }
    }
    SetProcessDPIAware();
}

static void gui_set_scale(u32 dpi) {
    if (dpi < 48u) dpi = 96u;
    gui_scale = (i32)((dpi * 1000u) / 96u);
    gui_pixel_width = gui_scaled((i64)gui_width);
    gui_pixel_height = gui_scaled((i64)gui_height);
    if (gui_pixel_width < 1) gui_pixel_width = 1;
    if (gui_pixel_height < 1) gui_pixel_height = 1;
}

/* -- back buffer ----------------------------------------------------- */

static void gui_free_buffer(void) {
    if (gui_memory == MUTYX_NULL) return;
    SelectObject(gui_memory, gui_previous);
    if (gui_bitmap != MUTYX_NULL) DeleteObject(gui_bitmap);
    DeleteDC(gui_memory);
    gui_memory = MUTYX_NULL;
    gui_bitmap = MUTYX_NULL;
    gui_previous = MUTYX_NULL;
    gui_pixels = MUTYX_NULL;
}

static void gui_create_buffer(void) {
    gui_bitmap_info info;
    for (i32 index = 0; index < 3; index++) info.colours[index] = 0;
    info.header.size = 40;
    info.header.width = gui_pixel_width;
    info.header.height = -gui_pixel_height; /* top-down: row 0 is the top */
    info.header.planes = 1;
    info.header.bits = 32;
    info.header.compression = 0;
    info.header.image_size = 0;
    info.header.x_pels = 0;
    info.header.y_pels = 0;
    info.header.used = 0;
    info.header.important = 0;
    gui_memory = CreateCompatibleDC(MUTYX_NULL);
    if (gui_memory == MUTYX_NULL) {
        rt_fail("MutyX runtime error MTX4006: window.open could not create a "
                "device context");
    }
    gui_bitmap = CreateDIBSection(gui_memory, &info, 0, (void **)&gui_pixels,
                                  MUTYX_NULL, 0);
    if (gui_bitmap == MUTYX_NULL) {
        rt_fail("MutyX runtime error MTX4006: window.open could not allocate "
                "the frame buffer");
    }
    gui_previous = SelectObject(gui_memory, gui_bitmap);
    /* The buffer starts as the card colour, so an antialiased edge never
       blends against an untouched (black) pixel. */
    {
        u64 count = (u64)gui_pixel_width * (u64)gui_pixel_height;
        for (u64 at = 0; at < count; at++) gui_pixels[at] = gui_corner_colour;
    }
}

/* A borderless window *is* its client area: there is no frame to
   subtract, and no title bar for the window manager to draw. */
static u32 gui_window_style(void) {
    if (gui_frameless) return MUTYX_WS_POPUP;
    return MUTYX_WS_CAPTION | MUTYX_WS_SYSMENU | MUTYX_WS_MINIMISE;
}

static void gui_window_rect(gui_rect *rect, u32 style) {
    if (gui_frameless) return;
    AdjustWindowRect(rect, style, 0);
}

/* A rounded window region clips an *opaque* borderless window, so the
   desktop shows through its corners instead of the frame buffer's fill.
   It does not do that for a translucent window: see the note at the call
   site, where the layered surface defeats the clip. */
static void gui_apply_region(void *window) {
#if defined(_WIN32)
    void *region;
    i32 radius;
    if (!gui_frameless || gui_corner_radius <= 0) return;
    if (window == MUTYX_NULL) return;
    radius = gui_scaled((i64)gui_corner_radius);
    if (radius < 1) radius = 1;
    region = CreateRoundRectRgn(0, 0, gui_pixel_width + 1,
                                gui_pixel_height + 1, radius * 2,
                                radius * 2);
    if (region == MUTYX_NULL) return;
    /* The system owns the region once it is set. */
    if (!SetWindowRgn(window, region, 1)) DeleteObject(region);
#else
    (void)window;
#endif
}

static void gui_create_window(const char *title) {
    gui_window_class cls;
    gui_rect rect;
    gui_rect wanted;
    u32 style;
    u32 ex_style;
    u32 dpi;
    u32 monitor_dpi;
    gui_declare_dpi_aware();
    dpi = gui_environment_dpi();
    if (dpi == 0) {
        dpi = GetDpiForSystem();
        if (dpi == 0) dpi = 96;
    }
    gui_set_scale(dpi);
    if (!gui_class_ready) {
        cls.style = MUTYX_CS_HREDRAW | MUTYX_CS_VREDRAW;
        cls.window_proc = (void *)gui_proc;
        cls.class_extra = 0;
        cls.window_extra = 0;
        cls.instance = GetModuleHandleA(MUTYX_NULL);
        cls.icon = MUTYX_NULL;
        cls.cursor = LoadCursorA(MUTYX_NULL, (const char *)32512); /* arrow */
        cls.background = MUTYX_NULL;
        cls.menu = MUTYX_NULL;
        cls.class_name = gui_class_name;
        if (!RegisterClassA(&cls)) {
            rt_fail("MutyX runtime error MTX4006: window.open could not "
                    "register the window class");
        }
        gui_class_ready = 1;
    }
    style = gui_window_style();
    ex_style = gui_opacity < 100 ? MUTYX_WS_EX_LAYERED : 0u;
    rect.left = 0;
    rect.top = 0;
    rect.right = gui_pixel_width;
    rect.bottom = gui_pixel_height;
    gui_window_rect(&rect, style);
    gui_window = CreateWindowExA(
        ex_style, gui_class_name, title, style, (i32)0x80000000,
        (i32)0x80000000, rect.right - rect.left, rect.bottom - rect.top,
        MUTYX_NULL, MUTYX_NULL, GetModuleHandleA(MUTYX_NULL), MUTYX_NULL);
    if (gui_window == MUTYX_NULL) {
        rt_fail("MutyX runtime error MTX4006: window.open could not create "
                "the window");
    }
    /* A translucent window composites against the desktop instead of
       painting over it.  `window.opacity` is set before the window
       exists, so the extended style is right from the first frame. */
    if (gui_opacity < 100) {
        i32 alpha = gui_opacity * 255 / 100;
        if (alpha < 1) alpha = 1;
        SetLayeredWindowAttributes(gui_window, 0, (unsigned char)alpha,
                                   MUTYX_LWA_ALPHA);
    }
    /* The window's own monitor is the authority on the scale: a window
       opened on a 150% monitor must not keep the primary monitor's
       size. */
    monitor_dpi = gui_environment_dpi();
    if (monitor_dpi == 0) monitor_dpi = GetDpiForWindow(gui_window);
    if (monitor_dpi != 0 && monitor_dpi != dpi) {
        gui_set_scale(monitor_dpi);
        wanted.left = 0;
        wanted.top = 0;
        wanted.right = gui_pixel_width;
        wanted.bottom = gui_pixel_height;
        gui_window_rect(&wanted, style);
        SetWindowPos(gui_window, MUTYX_NULL, 0, 0, wanted.right -
                         wanted.left, wanted.bottom - wanted.top,
                     MUTYX_SWP_NOMOVE | MUTYX_SWP_NOZORDER |
                         MUTYX_SWP_NOACTIVATE);
    }
    gui_create_buffer();
    ShowWindow(gui_window, 1);
    /* Cut the corners out of the window.  This works for an opaque
       window and does not for a translucent one: the region is set
       (`GetWindowRgn` reports COMPLEXREGION) and it clips GDI, but
       the compositor blends the whole layered surface, so the corner
       pixels keep the frame buffer's fill colour.  Applying it before
       `ShowWindow` as well made no difference; the real fix is
       per-pixel alpha through `UpdateLayeredWindow`, which is not
       implemented. */
    gui_apply_region(gui_window);
    UpdateWindow(gui_window);
}

/* -- painting -------------------------------------------------------- */

static void gui_paint_fill(i64 x, i64 y, i64 width, i64 height, i64 colour) {
    gui_rect rect;
    if (gui_pixels == MUTYX_NULL) return;
    rect.left = gui_scaled(x);
    rect.top = gui_scaled(y);
    rect.right = gui_scaled(x + width);
    rect.bottom = gui_scaled(y + height);
    if (rect.right <= rect.left || rect.bottom <= rect.top) return;
    FillRect(gui_memory, &rect, gui_brush(colour));
}

/* -- antialiased shapes ---------------------------------------------- */
/* GDI's `RoundRect` is aliased: a 14-pixel radius comes out as a       */
/* staircase, and a scaled display makes every step bigger.  `round`    */
/* and `ring` therefore write their own pixels, with the signed         */
/* distance to the rounded edge driving one pixel of coverage.          */
/* `fill` stays a GDI `FillRect`: an axis-aligned rectangle has no edge  */
/* to smooth.                                                          */

/* Newton's method, seeded by halving: the runtime links no libm. */
static float gui_sqrt(float value) {
    float guess = 1.0f;
    if (value <= 0.0f) return 0.0f;
    while (guess * guess < value) guess *= 2.0f;
    for (i32 step = 0; step < 6; step++) {
        guess = 0.5f * (guess + value / guess);
    }
    return guess;
}

/* Blend one pixel of the DIB, which stores 0x00RRGGBB. */
static void gui_blend(i32 x, i32 y, i64 colour, i32 alpha) {
    u32 source = (u32)colour & 0xFFFFFFu;
    u32 behind;
    u32 *pixel;
    i32 rest;
    i32 red, green, blue;
    if (gui_pixels == MUTYX_NULL || alpha <= 0) return;
    if (x < 0 || y < 0 || x >= gui_pixel_width || y >= gui_pixel_height) {
        return;
    }
    pixel = gui_pixels + (u64)y * (u64)gui_pixel_width + (u64)x;
    if (alpha >= 255) {
        *pixel = source;
        return;
    }
    behind = *pixel;
    rest = 255 - alpha;
    red = (((i32)((source >> 16) & 0xFFu) * alpha) +
           ((i32)((behind >> 16) & 0xFFu) * rest)) /
          255;
    green = (((i32)((source >> 8) & 0xFFu) * alpha) +
             ((i32)((behind >> 8) & 0xFFu) * rest)) /
            255;
    blue = (((i32)(source & 0xFFu) * alpha) +
            ((i32)(behind & 0xFFu) * rest)) /
           255;
    *pixel = ((u32)red << 16) | ((u32)green << 8) | (u32)blue;
}

static void gui_paint_round(i64 x, i64 y, i64 width, i64 height, i64 radius,
                            i64 colour, i32 filled) {
    float left, top, right, bottom, corner;
    float half_width, half_height, inner_width, inner_height;
    float centre_x, centre_y, thickness, margin;
    i32 first_x, first_y, last_x, last_y;
    if (gui_pixels == MUTYX_NULL) return;
    left = (float)gui_scaled(x);
    top = (float)gui_scaled(y);
    right = (float)gui_scaled(x + width);
    bottom = (float)gui_scaled(y + height);
    if (right <= left || bottom <= top) return;
    half_width = (right - left) * 0.5f;
    half_height = (bottom - top) * 0.5f;
    centre_x = left + half_width;
    centre_y = top + half_height;
    corner = (float)gui_scaled(radius);
    if (corner > half_width) corner = half_width;
    if (corner > half_height) corner = half_height;
    if (corner < 0.0f) corner = 0.0f;
    inner_width = half_width - corner;
    inner_height = half_height - corner;
    /* One layout pixel, in device pixels: a ring stays a hairline. */
    thickness = (float)gui_scale / 1000.0f;
    if (thickness < 1.0f) thickness = 1.0f;
    /* How far inside the shape a pixel must be to need no coverage maths:
       half a pixel for a fill, the whole stroke plus half a pixel for a
       ring, because the stroke is drawn just inside the edge. */
    margin = filled ? 0.5f : thickness + 0.5f;
    first_x = (i32)left;
    first_y = (i32)top;
    last_x = (i32)right;
    last_y = (i32)bottom;
    /* Shapes are allowed to hang off the frame (a halo behind the desk),
       and the pixels outside it are clipped by `gui_blend` anyway: walk
       only the part of the box that can land in the buffer. */
    if (first_x < 0) first_x = 0;
    if (first_y < 0) first_y = 0;
    if (last_x > gui_pixel_width) last_x = gui_pixel_width;
    if (last_y > gui_pixel_height) last_y = gui_pixel_height;
    for (i32 py = first_y; py < last_y; py++) {
        float away_y = ((float)py + 0.5f) - centre_y;
        if (away_y < 0.0f) away_y = -away_y;
        for (i32 px = first_x; px < last_x; px++) {
            float away_x = ((float)px + 0.5f) - centre_x;
            float outside_x, outside_y, inside, edge, alpha;
            if (away_x < 0.0f) away_x = -away_x;
            if (away_x <= half_width - margin &&
                away_y <= half_height - margin &&
                (away_x <= inner_width - margin ||
                 away_y <= inner_height - margin)) {
                /* Half a pixel inside: a fill is solid and a ring is
                   empty, so no coverage maths is needed. */
                if (filled) gui_blend(px, py, colour, 255);
                continue;
            }
            /* In the corner quadrant the distance is a square root, and a
               big round shape would spend one on every pixel.  Two squared
               comparisons settle the pixels that are certainly solid or
               certainly empty; only the two-pixel rim is measured. */
            if (away_x > inner_width && away_y > inner_height) {
                float dx = away_x - inner_width;
                float dy = away_y - inner_height;
                float square = dx * dx + dy * dy;
                float outer = corner + 2.0f;
                if (square > outer * outer) continue;
                if (filled) {
                    float solid = corner - 2.0f;
                    if (solid > 0.0f && square < solid * solid) {
                        gui_blend(px, py, colour, 255);
                        continue;
                    }
                } else {
                    float hole = corner - thickness - 2.0f;
                    if (hole > 0.0f && square < hole * hole) continue;
                }
            }
            outside_x = away_x - inner_width;
            outside_y = away_y - inner_height;
            inside = outside_x > outside_y ? outside_x : outside_y;
            if (outside_x < 0.0f) outside_x = 0.0f;
            if (outside_y < 0.0f) outside_y = 0.0f;
            edge = gui_sqrt(outside_x * outside_x + outside_y * outside_y) -
                   corner;
            if (inside < 0.0f) edge += inside;
            if (filled) {
                alpha = 0.5f - edge;
            } else {
                /* A ring fills the pixels just inside the edge: depth 0
                   is the boundary, depth == thickness the inner edge. */
                float depth = -edge;
                float inner = thickness - depth;
                alpha = 0.5f + (depth < inner ? depth : inner);
            }
            if (alpha <= 0.0f) continue;
            if (alpha >= 1.0f) {
                gui_blend(px, py, colour, 255);
            } else {
                gui_blend(px, py, colour, (i32)(alpha * 255.0f + 0.5f));
            }
        }
    }
}

static void gui_paint_line(i64 x1, i64 y1, i64 x2, i64 y2, i64 colour) {
    if (gui_pixels == MUTYX_NULL) return;
    SelectObject(gui_memory, gui_pen(colour));
    SelectObject(gui_memory, GetStockObject(MUTYX_HOLLOW_BRUSH));
    MoveToEx(gui_memory, gui_scaled(x1), gui_scaled(y1), MUTYX_NULL);
    LineTo(gui_memory, gui_scaled(x2), gui_scaled(y2));
}

static void gui_paint_text(i64 x, i64 y, const char *value, i64 size,
                           i64 weight, i64 colour) {
    i32 length = (i32)s_len(value);
    if (gui_pixels == MUTYX_NULL || length <= 0) return;
    SelectObject(gui_memory, gui_font(size, weight));
    SetTextColor(gui_memory, gui_colourref(colour));
    SetBkMode(gui_memory, 1); /* transparent */
    TextOutA(gui_memory, gui_scaled(x), gui_scaled(y), value, length);
}

static void gui_measure_text(const char *value, i64 size, i64 weight,
                             gui_size *result) {
    i32 length = (i32)s_len(value);
    result->width = 0;
    result->height = 0;
    if (gui_measure == MUTYX_NULL) gui_measure = CreateCompatibleDC(MUTYX_NULL);
    if (gui_measure == MUTYX_NULL || length <= 0) return;
    void *previous = SelectObject(gui_measure, gui_font(size, weight));
    GetTextExtentPoint32A(gui_measure, value, length, result);
    SelectObject(gui_measure, previous);
}

/* -- messages and presentation -------------------------------------- */

static void gui_pump(void) {
    gui_message message;
    while (PeekMessageA(&message, MUTYX_NULL, 0, 0, 1)) {
        if (message.message == 0x0012u) { /* WM_QUIT */
            gui_closed = 1;
            break;
        }
        TranslateMessage(&message);
        DispatchMessageA(&message);
    }
}

/* -- a bitmap snapshot, for debugging without a screen --------------- */

static void gui_put32(u8 *out, u32 value) {
    out[0] = (u8)(value & 0xFFu);
    out[1] = (u8)((value >> 8) & 0xFFu);
    out[2] = (u8)((value >> 16) & 0xFFu);
    out[3] = (u8)((value >> 24) & 0xFFu);
}

static void gui_write_bitmap(const char *path) {
    u8 header[54];
    i64 handle;
    u64 row_bytes = (u64)gui_pixel_width * 4u;
    u64 image_bytes = row_bytes * (u64)gui_pixel_height;
    if (gui_pixels == MUTYX_NULL) return;
    for (i32 index = 0; index < 54; index++) header[index] = 0;
    header[0] = 'B';
    header[1] = 'M';
    gui_put32(header + 2, (u32)(54u + image_bytes));
    gui_put32(header + 10, 54);
    gui_put32(header + 14, 40);
    gui_put32(header + 18, (u32)gui_pixel_width);
    gui_put32(header + 22, (u32)gui_pixel_height);
    header[26] = 1;  /* planes */
    header[28] = 32; /* bits per pixel */
    gui_put32(header + 34, (u32)image_bytes);
    gui_put32(header + 38, 2835);
    gui_put32(header + 42, 2835);
    handle = os_create(path);
    if (handle < 0) {
        rt_fail("MutyX runtime error MTX4006: cannot write the snapshot");
    }
    os_write_handle(handle, (const char *)header, 54);
    /* Bitmaps are bottom-up: the DIB is top-down, so walk it backwards. */
    for (i32 y = gui_pixel_height - 1; y >= 0; y--) {
        os_write_handle(handle, (const char *)(gui_pixels + (u64)y *
                                                (u64)gui_pixel_width),
                        row_bytes);
    }
    os_close(handle);
}

#else /* the ELF targets have no window layer */

static void gui_create_window(const char *title) {
    (void)title;
    rt_fail("MutyX runtime error MTX4006: window.open is not available on "
            "this target (managed mode and Windows natives only)");
}

#endif /* _WIN32 */

/* -- the module surface ---------------------------------------------- */

void mutyx_window_open(const char *title, i64 width, i64 height) {
    if (gui_open) return;
    if (width < 1 || height < 1 || width > MUTYX_GUI_MAX_SIZE ||
        height > MUTYX_GUI_MAX_SIZE) {
        rt_fail("MutyX runtime error MTX4011: window.open needs a size between "
                "1 and 4096 pixels");
    }
    gui_width = (i32)width;
    gui_height = (i32)height;
    gui_open = 1;
    gui_closed = 0;
    gui_frame = 0;
    gui_header = 0;
    gui_event_head = 0;
    gui_event_count = 0;
    gui_mouse_x = 0;
    gui_mouse_y = 0;
#if defined(_WIN32)
    {
        char script[32];
        u32 length;
        length = GetEnvironmentVariableA("MUTYX_WINDOW_KEYS", gui_script,
                                         sizeof gui_script);
        if (length > 0 && length < sizeof gui_script) {
            gui_script_length = (i32)length;
            gui_script_at = 0;
            gui_recording = 1;
        }
        length = GetEnvironmentVariableA("MUTYX_WINDOW_RECORD", script,
                                         sizeof script);
        if (length > 0 && length < sizeof script && script[0] != '0') {
            gui_recording = 1;
        }
        length = GetEnvironmentVariableA("MUTYX_WINDOW_SNAPSHOT",
                                         gui_snapshot, sizeof gui_snapshot);
        gui_snapshot_wanted = (length > 0 && length < sizeof gui_snapshot);
        length = GetEnvironmentVariableA("MUTYX_WINDOW_MOUSE",
                                         gui_mouse_script,
                                         sizeof gui_mouse_script);
        gui_mouse_length = (length > 0 &&
                            length < sizeof gui_mouse_script)
                               ? (i32)length
                               : 0;
        gui_mouse_at = 0;
        /* A snapshot draws quietly instead of recording: it is a picture of
           the frame, so the key script may still drive the program. */
        if (gui_snapshot_wanted) gui_recording = 0;
    }
#else
    gui_recording = 0;
#endif
    if (gui_recording) return;
    gui_scale = 1000;
    if (!gui_snapshot_wanted) {
        gui_create_window(title);
        gui_visible = 1;
        return;
    }
    gui_pixel_width = gui_width;
    gui_pixel_height = gui_height;
#if defined(_WIN32)
    {
        /* A snapshot honours MUTYX_WINDOW_DPI, so a scaled frame can be
           rendered and inspected on a 100% display. */
        u32 dpi = gui_environment_dpi();
        if (dpi != 0) gui_set_scale(dpi);
        gui_create_buffer();
    }
#endif
}

void mutyx_window_frameless(i64 radius, i64 colour) {
    /* Before `window.open`: a borderless popup whose client area is
       exactly the size the program asked for.  `radius` cuts the corners
       out of the window and `colour` is what the frame buffer starts as,
       so the antialiased edge has the card behind it, never black. */
    if (gui_open) return;
    gui_frameless = 1;
    gui_corner_radius = radius < 0 ? 0 : (i32)radius;
    gui_corner_colour = (u32)colour & 0xFFFFFFu;
}

void mutyx_window_opacity(i64 percent) {
    /* Before `window.open`: the whole window composites at `percent`
       percent, so a card can let the desktop tint it instead of
       covering the desktop with a picture of a card.  Both back ends
       clamp to 10..100: a window at 5% is one a user cannot find
       again. */
    if (gui_open) return;
    if (percent < 10) percent = 10;
    if (percent > 100) percent = 100;
    gui_opacity = (i32)percent;
}

void mutyx_window_drag(void) {
#if defined(_WIN32)
    if (gui_window == MUTYX_NULL) return;
    /* Hand the click to the window manager's own move loop: that is what
       a borderless window has instead of a title bar. */
    ReleaseCapture();
    SendMessageA(gui_window, MUTYX_WM_NCLBUTTONDOWN, MUTYX_HTCAPTION, 0);
#endif
}

void mutyx_window_close(void) {
    gui_open = 0;
    gui_closed = 1;
    gui_visible = 0;
    gui_frameless = 0;
    gui_corner_radius = 0;
    gui_corner_colour = 0;
    gui_opacity = 100;
    gui_mouse_length = 0;
    gui_mouse_at = 0;
#if defined(_WIN32)
    if (gui_window != MUTYX_NULL) {
        DestroyWindow(gui_window);
        gui_window = MUTYX_NULL;
    }
    gui_free_buffer();
#endif
}

void mutyx_window_fill(i64 x, i64 y, i64 width, i64 height, i64 colour) {
    if (width <= 0 || height <= 0) return;
    if (gui_recording) {
        gui_op_number("fill", x, y, width, height, 0, 0, 4);
        gui_hex("", colour);
        rt_write("\n", 1);
        return;
    }
#if defined(_WIN32)
    gui_paint_fill(x, y, width, height, colour);
#endif
}

void mutyx_window_round(i64 x, i64 y, i64 width, i64 height, i64 radius,
                        i64 colour) {
    if (width <= 0 || height <= 0) return;
    if (gui_recording) {
        gui_op_number("round", x, y, width, height, radius, 0, 5);
        gui_hex("", colour);
        rt_write("\n", 1);
        return;
    }
#if defined(_WIN32)
    gui_paint_round(x, y, width, height, radius, colour, 1);
#endif
}

void mutyx_window_ring(i64 x, i64 y, i64 width, i64 height, i64 radius,
                       i64 colour) {
    if (width <= 0 || height <= 0) return;
    if (gui_recording) {
        gui_op_number("ring", x, y, width, height, radius, 0, 5);
        gui_hex("", colour);
        rt_write("\n", 1);
        return;
    }
#if defined(_WIN32)
    gui_paint_round(x, y, width, height, radius, colour, 0);
#endif
}

void mutyx_window_line(i64 x1, i64 y1, i64 x2, i64 y2, i64 colour) {
    if (gui_recording) {
        gui_op_number("line", x1, y1, x2, y2, 0, 0, 4);
        gui_hex("", colour);
        rt_write("\n", 1);
        return;
    }
#if defined(_WIN32)
    gui_paint_line(x1, y1, x2, y2, colour);
#endif
}

void mutyx_window_text(const char *value, i64 x, i64 y, i64 size, i64 weight,
                       i64 colour) {
    if (gui_recording) {
        gui_op_number("text", x, y, size, weight, 0, 0, 4);
        gui_hex("", colour);
        rt_write(" ", 1);
        rt_text(value);
        rt_write("\n", 1);
        return;
    }
#if defined(_WIN32)
    gui_paint_text(x, y, value, size, weight, colour);
#endif
}

/* Width of a Text in layout units.  Both modes ask GDI, so a centred control
   lands on the same pixel in managed and native builds. */
i64 mutyx_window_text_width(const char *value, i64 size, i64 weight) {
#if defined(_WIN32)
    gui_size measured;
    gui_measure_text(value, size, weight, &measured);
    if (gui_scale == 1000) return (i64)measured.width;
    return (i64)((i32)measured.width * 1000 + gui_scale / 2) / gui_scale;
#else
    (void)value;
    (void)size;
    (void)weight;
    return 0;
#endif
}

i64 mutyx_window_text_height(i64 size, i64 weight) {
#if defined(_WIN32)
    gui_size measured;
    gui_measure_text("Ag", size, weight, &measured);
    if (gui_scale == 1000) return (i64)measured.height;
    return (i64)((i32)measured.height * 1000 + gui_scale / 2) / gui_scale;
#else
    (void)size;
    (void)weight;
    return 0;
#endif
}

void mutyx_window_present(void) {
    if (!gui_recording) {
#if defined(_WIN32)
        gui_pump();
        if (gui_visible && gui_window != MUTYX_NULL && gui_memory != MUTYX_NULL) {
            void *dc = GetDC(gui_window);
            if (dc != MUTYX_NULL) {
                BitBlt(dc, 0, 0, gui_pixel_width, gui_pixel_height, gui_memory, 0,
                       0, MUTYX_SRCCOPY);
                ReleaseDC(gui_window, dc);
            }
        }
        if (gui_snapshot_wanted) gui_write_bitmap(gui_snapshot);
#endif
    }
    gui_frame++;
    gui_header = 0;
}

char *mutyx_window_event(void) {
    u32 code;
#if defined(_WIN32)
    gui_advance_mouse();
#endif
    /* A `MUTYX_WINDOW_KEYS` script replaces the real keyboard, one event per
       call, exactly like the managed runtime: that is what lets the tests
       drive a GUI with no screen. */
    if (gui_script_length > 0) {
        i32 start;
        i64 length;
        while (gui_script_at < gui_script_length &&
               gui_script[gui_script_at] == ' ') {
            gui_script_at++;
        }
        if (gui_script_at >= gui_script_length) return text_copy("", 0);
        start = gui_script_at;
        while (gui_script_at < gui_script_length &&
               gui_script[gui_script_at] != ',') {
            gui_script_at++;
        }
        length = (i64)(gui_script_at - start);
        if (gui_script_at < gui_script_length) gui_script_at++;
        return text_copy(gui_script + start, (u64)length);
    }
    code = gui_pull_event();
    if (code == 0) return text_copy("", 0);
    return gui_event_text(code);
}

i64 mutyx_window_mouse_x(void) {
    if (gui_scale == 1000) return (i64)gui_mouse_x;
    return (i64)((i32)gui_mouse_x * 1000 + gui_scale / 2) / gui_scale;
}

i64 mutyx_window_mouse_y(void) {
    if (gui_scale == 1000) return (i64)gui_mouse_y;
    return (i64)((i32)gui_mouse_y * 1000 + gui_scale / 2) / gui_scale;
}

i64 mutyx_window_closed(void) { return (i64)gui_closed; }

i64 mutyx_window_visible(void) { return (i64)gui_visible; }

void mutyx_main(void);

#if defined(_WIN32)
__attribute__((noreturn)) void mainCRTStartup(void) {
    mutyx_main();
    os_exit(0);
}
#else
__attribute__((noreturn)) void _start(void) {
    mutyx_main();
    os_exit(0);
}
#endif
"""

RUNTIME_SOURCE = (
    _SOURCE.replace("@ARENA_BYTES@", str(ARENA_BYTES)).replace(
        "@READ_BYTES_LIMIT@", str(READ_BYTES_LIMIT)
    )
)
