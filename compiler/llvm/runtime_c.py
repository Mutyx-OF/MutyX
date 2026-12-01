"""The freestanding native runtime for the MutyX LLVM back end.

The runtime is plain C with no includes and no libc: it talks to the OS with
three primitives only (write, exit and, on Windows, ``WriteFile``).  Clang
compiles it *for the selected target*, so one IR module plus this file produces
a Windows PE executable, a Linux ELF or a FreeBSD ELF from the same MutyX
source.

Design notes
------------
* Memory comes from a 2 GiB OS-reserved virtual arena; Windows commits pages as
  needed and POSIX maps demand-paged memory. There is no ``free`` or collector,
  so native Text temporaries accumulate (documented in ``docs/llvm.md``).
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
__declspec(dllimport) i32 __stdcall GetFileSizeEx(void *handle, i64 *size);
__declspec(dllimport) i32 __stdcall DeleteFileA(const char *name);
__declspec(dllimport) i32 __stdcall CreatePipe(void **read_pipe,
                                               void **write_pipe,
                                               void *security,
                                               ulong size);
__declspec(dllimport) i32 __stdcall SetHandleInformation(void *handle,
                                                         u32 mask, u32 flags);
__declspec(dllimport) i32 __stdcall CreateProcessA(
    const char *application, char *command_line, void *process_attributes,
    void *thread_attributes, i32 inherit_handles, u32 flags, void *environment,
    const char *directory, void *startup_info, void *process_info);
__declspec(dllimport) i32 __stdcall PeekNamedPipe(
    void *pipe, void *buffer, ulong buffer_size, ulong *bytes_read,
    ulong *available, ulong *bytes_left);
__declspec(dllimport) i32 __stdcall GetExitCodeProcess(void *process,
                                                      u32 *exit_code);
__declspec(dllimport) i32 __stdcall TerminateProcess(void *process,
                                                     u32 exit_code);
__declspec(dllimport) u32 __stdcall WaitForSingleObject(void *handle,
                                                        u32 milliseconds);
__declspec(dllimport) u32 __stdcall GetCurrentThreadId(void);
__declspec(dllimport) void __stdcall ExitThread(u32 code);
__declspec(dllimport) void *__stdcall VirtualAlloc(void *address, u64 size,
                                                    u32 allocation_type,
                                                    u32 protection);
__declspec(dllimport) i32 __stdcall VirtualFree(void *address, u64 size,
                                                u32 free_type);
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
__declspec(dllimport) i32 __stdcall SetEnvironmentVariableA(
    const char *name, const char *value);
__declspec(dllimport) unsigned short *__stdcall GetCommandLineW(void);
__declspec(dllimport) unsigned short **__stdcall CommandLineToArgvW(
    const unsigned short *command_line, i32 *argument_count);
__declspec(dllimport) void *__stdcall LocalFree(void *memory);
__declspec(dllimport) i32 __stdcall WideCharToMultiByte(
    u32 code_page, u32 flags, const unsigned short *wide, i32 wide_length,
    char *output, i32 output_length, const char *default_character,
    i32 *used_default_character);
__declspec(dllimport) u32 __stdcall GetTickCount(void);
__declspec(dllimport) u32 __stdcall GetActiveProcessorCount(unsigned short group);
__declspec(dllimport) void *__stdcall CreateThread(
    void *attributes, ulong stack_size, u32 (__stdcall *start)(void *),
    void *argument, u32 flags, u32 *thread_id);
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

static i64 os_write_handle(i64 handle, const char *data, u64 length) {
    u64 total = 0;
    while (total < length) {
        ulong written = 0;
        if (!WriteFile((void *)handle, data + total, (ulong)(length - total),
                       &written, MUTYX_NULL) || written == 0) {
            return -1;
        }
        total += (u64)written;
    }
    return (i64)total;
}

static i32 os_file_exists(const char *path) {
    return GetFileAttributesA(path) != 0xFFFFFFFFu;
}

static i32 os_is_directory(const char *path) {
    u32 attributes = GetFileAttributesA(path);
    return attributes != 0xFFFFFFFFu && (attributes & 0x10u) != 0;
}

static i64 os_file_size(const char *path) {
    void *handle = CreateFileA(path, 0x80000000u, 1u, MUTYX_NULL, 3u, 0x80u,
                               MUTYX_NULL);
    i64 size = -1;
    if (handle == (void *)(i64)-1) return -1;
    if (!GetFileSizeEx(handle, &size)) size = -1;
    CloseHandle(handle);
    return size;
}

static i32 os_remove_file(const char *path) {
    return DeleteFileA(path) ? 1 : 0;
}

/* Console input: 1 when stdin is a real console, so a key can be polled. */
static i32 os_is_console(void) {
    ulong mode = 0;
    void *handle = GetStdHandle((ulong)-10);
    if (handle == MUTYX_NULL || handle == (void *)(i64)-1) return 0;
    return GetConsoleMode(handle, &mode) ? 1 : 0;
}

static i32 os_is_stdout_console(void) {
    ulong mode = 0;
    void *handle = GetStdHandle((ulong)-11);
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

typedef struct {
    i32 length;
    void *security_descriptor;
    i32 inherit;
} os_security_attributes;

typedef struct {
    u32 cb;
    char *reserved;
    char *desktop;
    char *title;
    u32 x, y, x_size, y_size, x_chars, y_chars, fill_attribute, flags;
    short show_window;
    short reserved_size;
    char *reserved_data;
    void *stdin_handle;
    void *stdout_handle;
    void *stderr_handle;
} os_startup_info_a;

typedef struct {
    void *process;
    void *thread;
    u32 process_id;
    u32 thread_id;
} os_process_information;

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
#define MUTYX_SYS_UNLINK 10
#define MUTYX_SYS_LSEEK 478
#define MUTYX_SYS_FORK 2
#define MUTYX_SYS_PIPE 42
#define MUTYX_SYS_DUP2 90
#define MUTYX_SYS_EXECVE 59
#define MUTYX_SYS_WAIT4 7
#define MUTYX_SYS_POLL 209
#define MUTYX_SYS_FCNTL 92
#define MUTYX_SYS_KILL 37
#define MUTYX_SYS_EXIT 1
#define MUTYX_SYS_CLOCK 232
#define MUTYX_SYS_NANOSLEEP 240
#define MUTYX_SYS_SYSCTL 202
#define MUTYX_SYS_THR_EXIT 431
#define MUTYX_SYS_THR_NEW 455
#define MUTYX_SYS_GETTHRID 432
#else
#define MUTYX_SYS_READ 0
#define MUTYX_SYS_WRITE 1
#define MUTYX_SYS_OPEN 2
#define MUTYX_SYS_CLOSE 3
#define MUTYX_SYS_UNLINK 87
#define MUTYX_SYS_LSEEK 8
#define MUTYX_SYS_FORK 57
#define MUTYX_SYS_PIPE 22
#define MUTYX_SYS_DUP2 33
#define MUTYX_SYS_EXECVE 59
#define MUTYX_SYS_WAIT4 61
#define MUTYX_SYS_POLL 7
#define MUTYX_SYS_FCNTL 72
#define MUTYX_SYS_KILL 62
#define MUTYX_SYS_EXIT 60
#define MUTYX_SYS_CLOCK 228
#define MUTYX_SYS_NANOSLEEP 35
#define MUTYX_SYS_GETTID 186
#endif

static i64 os_syscall3(i64 number, i64 a, i64 b, i64 c) {
    i64 result;
    __asm__ volatile("syscall"
                     : "=a"(result)
                     : "a"(number), "D"(a), "S"(b), "d"(c)
                     : "rcx", "r11", "memory");
    return result;
}

static i64 os_syscall4(i64 number, i64 a, i64 b, i64 c, i64 d) {
    i64 result;
    register i64 fourth __asm__("r10") = d;
    __asm__ volatile("syscall"
                     : "=a"(result)
                     : "a"(number), "D"(a), "S"(b), "d"(c), "r"(fourth)
                     : "rcx", "r11", "memory");
    return result;
}

static i64 os_syscall6(i64 number, i64 a, i64 b, i64 c, i64 d, i64 e, i64 f);

#if !defined(__FreeBSD__)
/* Linux clone starts on the supplied stack, so this trampoline must not use a
   compiler-generated frame that still points into the parent's stack. */
__attribute__((naked)) static i64 os_clone_thread(void *stack_top, i64 flags,
                                                 void *argument,
                                                 void (*start)(void *)) {
    __asm__ volatile(
        "mov %rdi, %r9\n"
        "mov %rsi, %r8\n"
        "sub $16, %r9\n"
        "mov %rdx, 0(%r9)\n"
        "mov %rcx, 8(%r9)\n"
        "mov $56, %rax\n"
        "mov %r8, %rdi\n"
        "mov %r9, %rsi\n"
        "xor %rdx, %rdx\n"
        "xor %r10, %r10\n"
        "xor %r8, %r8\n"
        "syscall\n"
        "test %rax, %rax\n"
        "jnz 1f\n"
        "mov 0(%rsp), %rdi\n"
        "mov 8(%rsp), %rax\n"
        "call *%rax\n"
        "mov $60, %rax\n"
        "xor %rdi, %rdi\n"
        "syscall\n"
        "ud2\n"
        "1: ret\n");
}
#endif

static i32 os_process_pipe(i32 descriptors[2]) {
#if defined(__FreeBSD__)
    i64 first, second;
    __asm__ volatile("syscall"
                     : "=a"(first), "=d"(second)
                     : "a"((i64)MUTYX_SYS_PIPE)
                     : "rcx", "r11", "memory");
    if (first < 0) return -1;
    descriptors[0] = (i32)first;
    descriptors[1] = (i32)second;
    return 0;
#else
    return os_syscall3(MUTYX_SYS_PIPE, (i64)descriptors, 0, 0) < 0 ? -1 : 0;
#endif
}

static i64 os_process_fork(void) {
    return os_syscall3(MUTYX_SYS_FORK, 0, 0, 0);
}

static void os_process_dup2(i32 source, i32 destination) {
    os_syscall3(MUTYX_SYS_DUP2, source, destination, 0);
}

static i64 os_process_execve(const char *path, char **arguments,
                             char **environment) {
    return os_syscall3(MUTYX_SYS_EXECVE, (i64)path, (i64)arguments,
                       (i64)environment);
}

static i64 os_process_wait(i64 process, i32 *status, i32 options) {
    return os_syscall4(MUTYX_SYS_WAIT4, process, (i64)status, options, 0);
}

static i64 os_process_cloexec(i32 descriptor) {
    return os_syscall3(MUTYX_SYS_FCNTL, descriptor, 2, 1);
}

static void os_write(i32 fd, const char *data, u64 length) {
    os_syscall3(MUTYX_SYS_WRITE, (i64)fd, (i64)data, (i64)length);
}

static i64 os_open(const char *path) {
    return os_syscall3(MUTYX_SYS_OPEN, (i64)path, 0, 0);
}

static i64 os_create(const char *path) {
#if defined(__FreeBSD__)
    return os_syscall3(MUTYX_SYS_OPEN, (i64)path, 1537, 438);
#else
    return os_syscall3(MUTYX_SYS_OPEN, (i64)path, 577, 438);
#endif
}

static i64 os_write_handle(i64 handle, const char *data, u64 length) {
    u64 written = 0;
    while (written < length) {
        i64 count = os_syscall3(MUTYX_SYS_WRITE, handle,
                                (i64)(data + written), (i64)(length - written));
        if (count <= 0) return -1;
        written += (u64)count;
    }
    return (i64)written;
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

static i32 os_is_directory(const char *path) {
#if defined(__FreeBSD__)
    const i64 directory_flag = 0x20000;
#else
    const i64 directory_flag = 0x10000;
#endif
    i64 handle = os_syscall3(MUTYX_SYS_OPEN, (i64)path, directory_flag, 0);
    if (handle < 0) return 0;
    os_close(handle);
    return 1;
}

static i64 os_file_size(const char *path) {
    i64 handle = os_open(path);
    if (handle < 0) return -1;
    i64 size = os_syscall3(MUTYX_SYS_LSEEK, handle, 0, 2);
    os_close(handle);
    return size < 0 ? -1 : size;
}

static i32 os_remove_file(const char *path) {
    return os_syscall3(MUTYX_SYS_UNLINK, (i64)path, 0, 0) == 0;
}

/* The ELF targets have no keyboard layer yet, but can detect a terminal by
   querying the platform's terminal attributes on standard output. */
static i32 os_is_console(void) { return 0; }

static i32 os_is_stdout_console(void) {
    u8 state[256] = {0};
#if defined(__FreeBSD__)
    return os_syscall3(54, 1, 0x402c7413, (i64)state) == 0;
#else
    return os_syscall3(16, 1, 0x5401, (i64)state) == 0;
#endif
}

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

i64 mutyx_cpu_count(void) {
#if defined(_WIN32)
    u32 count = GetActiveProcessorCount((unsigned short)0xFFFFu);
    return count > 0 ? (i64)count : 1;
#elif defined(__FreeBSD__)
    i32 mib[2] = {6, 3}; /* CTL_HW, HW_NCPU */
    i32 count = 0;
    u64 size = sizeof(count);
    i64 result = os_syscall6(MUTYX_SYS_SYSCTL, (i64)mib, 2, (i64)&count,
                             (i64)&size, 0, 0);
    return result == 0 && size >= sizeof(count) && count > 0 ? count : 1;
#else
    i64 descriptor = os_open("/sys/devices/system/cpu/possible");
    if (descriptor < 0) return 1;
    char input[512];
    i64 length = os_read_handle(descriptor, input, sizeof(input) - 1);
    os_close(descriptor);
    if (length <= 0 || length >= sizeof(input) - 1) return 1;
    input[length] = 0;
    i64 total = 0, value = 0, range_start = 0;
    i32 have_value = 0, is_range = 0;
    for (i64 at = 0; at <= length; at++) {
        char ch = input[at];
        if (ch >= '0' && ch <= '9') {
            value = value * 10 + (ch - '0');
            have_value = 1;
        } else if (ch == '-' && have_value) {
            range_start = value;
            value = 0;
            have_value = 0;
            is_range = 1;
        } else {
            if (have_value) total += is_range ? value - range_start + 1 : 1;
            value = 0;
            range_start = 0;
            have_value = 0;
            is_range = 0;
        }
    }
    return total > 0 ? total : 1;
#endif
}

/* ------------------------------------------------------------------ */
/* Memory: bump allocator over an OS-reserved virtual arena.           */
/* ------------------------------------------------------------------ */
#define MUTYX_ARENA_BYTES ((u64)@ARENA_BYTES@ull)
static u8 *g_arena = MUTYX_NULL;
static volatile i64 g_arena_init = 0;
static u64 g_arena_used = 0;
static void rt_error(const char *data, u64 length);

static u64 s_len(const char *text) {
    u64 length = 0;
    while (text[length] != 0) length++;
    return length;
}

static void *mutyx_arena_reserve(void) {
#if defined(_WIN32)
    return VirtualAlloc(MUTYX_NULL, MUTYX_ARENA_BYTES, 0x2000u, 0x04u);
#elif defined(__FreeBSD__)
    i64 address = os_syscall6(477, 0, MUTYX_ARENA_BYTES, 3, 0x1002, -1, 0);
    return address < 0 ? MUTYX_NULL : (void *)address;
#else
    i64 address = os_syscall6(9, 0, MUTYX_ARENA_BYTES, 3, 0x22, -1, 0);
    return address < 0 ? MUTYX_NULL : (void *)address;
#endif
}

static u8 *mutyx_arena_base(void) {
    i64 state = __atomic_load_n(&g_arena_init, __ATOMIC_ACQUIRE);
    if (state == 2) return g_arena;
    i64 expected = 0;
    if (__atomic_compare_exchange_n(&g_arena_init, &expected, 1, 0,
                                    __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
        g_arena = (u8 *)mutyx_arena_reserve();
        if (g_arena == MUTYX_NULL) {
            const char *message = "MutyX runtime error: cannot reserve native arena\n";
            rt_error(message, s_len(message));
            os_exit(70);
        }
        __atomic_store_n(&g_arena_init, 2, __ATOMIC_RELEASE);
        return g_arena;
    }
    while (__atomic_load_n(&g_arena_init, __ATOMIC_ACQUIRE) != 2) {}
    return g_arena;
}

static i32 mutyx_arena_commit(u64 offset, u64 size) {
#if defined(_WIN32)
    u64 page_start = offset & ~4095ull;
    u64 page_end = (offset + size + 4095ull) & ~4095ull;
    return VirtualAlloc(g_arena + page_start, page_end - page_start,
                        0x1000u, 0x04u) != MUTYX_NULL;
#else
    (void)offset;
    (void)size;
    return 1;
#endif
}

/* MutyX Text uses UTF-8 internally. U+0000 is encoded as the two-byte
   modified-UTF-8 sequence C0 80 so every value remains NUL-terminated. */
static u64 utf8_width(const char *text, u64 at) {
    u8 first = (u8)text[at];
    if (first < 0x80u) return 1;
    if (first == 0xC0u && (u8)text[at + 1] == 0x80u) return 2;
    if ((first & 0xE0u) == 0xC0u) return 2;
    if ((first & 0xF0u) == 0xE0u) return 3;
    if ((first & 0xF8u) == 0xF0u) return 4;
    return 1;
}

static u32 utf8_code(const char *text, u64 at) {
    u8 first = (u8)text[at];
    if (first < 0x80u) return first;
    if (first == 0xC0u && (u8)text[at + 1] == 0x80u) return 0;
    if ((first & 0xE0u) == 0xC0u) {
        return ((u32)(first & 0x1Fu) << 6) | ((u8)text[at + 1] & 0x3Fu);
    }
    if ((first & 0xF0u) == 0xE0u) {
        return ((u32)(first & 0x0Fu) << 12) |
               ((u32)((u8)text[at + 1] & 0x3Fu) << 6) |
               ((u8)text[at + 2] & 0x3Fu);
    }
    if ((first & 0xF8u) == 0xF0u) {
        return ((u32)(first & 7u) << 18) |
               ((u32)((u8)text[at + 1] & 0x3Fu) << 12) |
               ((u32)((u8)text[at + 2] & 0x3Fu) << 6) |
               ((u8)text[at + 3] & 0x3Fu);
    }
    return first;
}

static u64 utf8_count(const char *text) {
    u64 bytes = s_len(text), count = 0;
    for (u64 at = 0; at < bytes; count++) at += utf8_width(text, at);
    return count;
}

static u64 utf8_offset(const char *text, u64 character) {
    u64 bytes = s_len(text), at = 0;
    while (character > 0 && at < bytes) {
        at += utf8_width(text, at);
        character--;
    }
    return at;
}

static u32 utf8_code_at(const char *text, u64 character) {
    return utf8_code(text, utf8_offset(text, character));
}

static u64 utf8_encode(u32 code, char *out) {
    if (code == 0) {
        out[0] = (char)0xC0;
        out[1] = (char)0x80;
        return 2;
    }
    if (code < 0x80u) { out[0] = (char)code; return 1; }
    if (code < 0x800u) {
        out[0] = (char)(0xC0u | (code >> 6));
        out[1] = (char)(0x80u | (code & 0x3Fu));
        return 2;
    }
    if (code < 0x10000u) {
        out[0] = (char)(0xE0u | (code >> 12));
        out[1] = (char)(0x80u | ((code >> 6) & 0x3Fu));
        out[2] = (char)(0x80u | (code & 0x3Fu));
        return 3;
    }
    out[0] = (char)(0xF0u | (code >> 18));
    out[1] = (char)(0x80u | ((code >> 12) & 0x3Fu));
    out[2] = (char)(0x80u | ((code >> 6) & 0x3Fu));
    out[3] = (char)(0x80u | (code & 0x3Fu));
    return 4;
}

static void rt_text(const char *text) {
    u64 bytes = s_len(text), start = 0;
    for (u64 at = 0; at < bytes;) {
        if ((u8)text[at] == 0xC0u && at + 1 < bytes &&
            (u8)text[at + 1] == 0x80u) {
            if (at > start) os_write(1, text + start, at - start);
            u8 zero = 0;
            os_write(1, (const char *)&zero, 1);
            at += 2;
            start = at;
        } else {
            at += utf8_width(text, at);
        }
    }
    if (bytes > start) os_write(1, text + start, bytes - start);
}

static void rt_error_text(const char *text) {
    u64 bytes = s_len(text), start = 0;
    for (u64 at = 0; at < bytes;) {
        if ((u8)text[at] == 0xC0u && at + 1 < bytes &&
            (u8)text[at + 1] == 0x80u) {
            if (at > start) os_write(2, text + start, at - start);
            u8 zero = 0;
            os_write(2, (const char *)&zero, 1);
            at += 2;
            start = at;
        } else {
            at += utf8_width(text, at);
        }
    }
    if (bytes > start) os_write(2, text + start, bytes - start);
}

static void rt_write(const char *data, u64 length) { os_write(1, data, length); }
static void rt_error(const char *data, u64 length) { os_write(2, data, length); }
static __attribute__((noreturn)) void rt_fail(const char *message);
char *mutyx_i64_to_text(i64 value);
i64 mutyx_list_len(const void *handle);
i64 mutyx_list_get(const void *handle, i64 index);
void mutyx_list_set(const void *handle, i64 index, i64 value);
void *mutyx_list_clone(const void *handle);

void *mutyx_alloc(u64 size) {
    u64 capacity = MUTYX_ARENA_BYTES;
    if (size > capacity || size > (u64)-1 - 15u) {
        const char *message = "MutyX runtime error: native arena exhausted\n";
        rt_error(message, s_len(message));
        os_exit(70);
    }
    u64 aligned = (size + 15u) & ~15ull;
    u64 offset;
    for (;;) {
        offset = __atomic_load_n(&g_arena_used, __ATOMIC_RELAXED);
        if (offset > capacity - aligned) {
            const char *message = "MutyX runtime error: native arena exhausted\n";
            rt_error(message, s_len(message));
            os_exit(70);
        }
        u64 next = offset + aligned;
        if (__atomic_compare_exchange_n(&g_arena_used, &offset, next, 0,
                                        __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
            break;
        }
    }
    u8 *base = mutyx_arena_base();
    if (!mutyx_arena_commit(offset, aligned)) {
        const char *message = "MutyX runtime error: cannot commit native arena\n";
        rt_error(message, s_len(message));
        os_exit(70);
    }
    return &base[offset];
}

typedef struct {
    volatile i64 valid;
    volatile i64 done;
    volatile i64 result;
    volatile i64 result_kind;
    const char *result_type_name;
    volatile i64 native_id;
    const char *error_message;
    char error_code[16];
    void (*callback)(void *);
    void *callback_data;
#if defined(_WIN32)
    void *native_handle;
#endif
} mutyx_thread_record;

#define MUTYX_THREAD_LIMIT 1024
#define MUTYX_THREAD_STACK (1024u * 1024u)
static mutyx_thread_record g_threads[MUTYX_THREAD_LIMIT];
static volatile i64 g_thread_count = 0;

static i64 mutyx_os_thread_id(void) {
#if defined(_WIN32)
    return (i64)GetCurrentThreadId();
#elif defined(__FreeBSD__)
    return os_syscall3(MUTYX_SYS_GETTHRID, 0, 0, 0);
#else
    return os_syscall3(MUTYX_SYS_GETTID, 0, 0, 0);
#endif
}

static __attribute__((noreturn)) void mutyx_os_thread_exit(void) {
#if defined(_WIN32)
    ExitThread(1);
    for (;;) {}
#elif defined(__FreeBSD__)
    os_syscall3(MUTYX_SYS_THR_EXIT, 0, 0, 0);
    for (;;) {}
#else
    os_syscall3(MUTYX_SYS_EXIT, 1, 0, 0);
    for (;;) {}
#endif
}

static mutyx_thread_record *mutyx_thread_current(void) {
    i64 id = mutyx_os_thread_id();
    i64 count = __atomic_load_n(&g_thread_count, __ATOMIC_ACQUIRE);
    if (count > MUTYX_THREAD_LIMIT) count = MUTYX_THREAD_LIMIT;
    for (i64 index = 0; index < count; index++) {
        mutyx_thread_record *record = &g_threads[index];
        if (__atomic_load_n(&record->valid, __ATOMIC_ACQUIRE) &&
            __atomic_load_n(&record->native_id, __ATOMIC_ACQUIRE) == id)
            return record;
    }
    return MUTYX_NULL;
}

static __attribute__((noreturn)) void mutyx_thread_abort(
    mutyx_thread_record *record, const char *message) {
    const char *marker = "MutyX runtime error ";
    u64 prefix_length = s_len(marker), marker_at = 0;
    while (marker_at < prefix_length && message[marker_at] == marker[marker_at])
        marker_at++;
    const char *code_start = message + prefix_length;
    const char *message_start = message;
    if (marker_at == prefix_length) {
        u64 code_length = 0;
        while (code_start[code_length] != 0 && code_start[code_length] != ':' &&
               code_length < sizeof(record->error_code) - 1) code_length++;
        for (u64 index = 0; index < code_length; index++)
            record->error_code[index] = code_start[index];
        record->error_code[code_length] = 0;
        message_start = code_start + code_length;
        if (message_start[0] == ':' && message_start[1] == ' ') message_start += 2;
    } else {
        const char *fallback = "MTX4001";
        for (u64 index = 0; index < 8; index++) record->error_code[index] = fallback[index];
    }
    record->error_message = message_start;
    __atomic_store_n(&record->done, 1, __ATOMIC_RELEASE);
    mutyx_os_thread_exit();
}

void mutyx_thread_set_result(void *record_handle, i64 result, i64 kind,
                             const char *type_name) {
    mutyx_thread_record *record = (mutyx_thread_record *)record_handle;
    record->result = result;
    record->result_kind = kind;
    record->result_type_name = type_name;
}

void *mutyx_thread_data(void *record_handle) {
    return ((mutyx_thread_record *)record_handle)->callback_data;
}

#if defined(_WIN32)
static u32 __stdcall mutyx_thread_start(void *argument) {
    mutyx_thread_record *record = (mutyx_thread_record *)argument;
    __atomic_store_n(&record->native_id, mutyx_os_thread_id(), __ATOMIC_RELEASE);
    record->callback(record);
    __atomic_store_n(&record->done, 1, __ATOMIC_RELEASE);
    return 0;
}
#else
typedef struct {
    void (*start_func)(void *);
    void *argument;
    char *stack_base;
    u64 stack_size;
    char *tls_base;
    u64 tls_size;
    long *child_tid;
    long *parent_tid;
    i32 flags;
    void *rtp;
    void *spare[3];
} os_thr_param;

static void mutyx_thread_start(void *argument) {
    mutyx_thread_record *record = (mutyx_thread_record *)argument;
    __atomic_store_n(&record->native_id, mutyx_os_thread_id(), __ATOMIC_RELEASE);
    record->callback(record);
    __atomic_store_n(&record->done, 1, __ATOMIC_RELEASE);
#if defined(__FreeBSD__)
    os_syscall3(MUTYX_SYS_THR_EXIT, 0, 0, 0);
    for (;;) {}
#endif
}
#endif

i64 mutyx_thread_spawn(void (*callback)(void *), void *callback_data,
                       const char *task_name) {
    if (callback == MUTYX_NULL) {
        const char *prefix = "MutyX runtime error MTX4011: threads.spawn: there is no task named '";
        rt_error(prefix, s_len(prefix));
        rt_error_text(task_name == MUTYX_NULL ? "" : task_name);
        rt_error("'.\n", 3);
        os_exit(1);
    }
    i64 index = __atomic_fetch_add(&g_thread_count, 1, __ATOMIC_RELAXED);
    if (index < 0 || index >= MUTYX_THREAD_LIMIT)
        rt_fail("MutyX runtime error MTX4011: native thread limit exceeded");
    mutyx_thread_record *record = &g_threads[index];
    record->done = 0;
    record->result = 0;
    record->result_kind = -1;
    record->result_type_name = MUTYX_NULL;
    record->native_id = 0;
    record->error_message = MUTYX_NULL;
    record->error_code[0] = 0;
    record->callback = callback;
    record->callback_data = callback_data;
    __atomic_store_n(&record->valid, 1, __ATOMIC_RELEASE);
#if defined(_WIN32)
    record->native_handle = CreateThread(MUTYX_NULL, 0, mutyx_thread_start,
                                         record, 0, MUTYX_NULL);
    if (record->native_handle == MUTYX_NULL) {
        record->valid = 0;
        return -1;
    }
#elif defined(__FreeBSD__)
    char *stack = (char *)mutyx_alloc(MUTYX_THREAD_STACK);
    os_thr_param parameters = {0};
    parameters.start_func = mutyx_thread_start;
    parameters.argument = record;
    parameters.stack_base = stack;
    parameters.stack_size = MUTYX_THREAD_STACK;
    parameters.child_tid = (long *)&record->native_id;
    if (os_syscall3(MUTYX_SYS_THR_NEW, (i64)&parameters,
                    sizeof(parameters), 0) < 0) {
        record->valid = 0;
        return -1;
    }
#else
    char *stack = (char *)mutyx_alloc(MUTYX_THREAD_STACK);
    /* CLONE_VM | CLONE_FS | CLONE_FILES | CLONE_SIGHAND | CLONE_THREAD |
       CLONE_SYSVSEM.  No signal is delivered when the worker returns. */
    i64 thread_id = os_clone_thread(stack + MUTYX_THREAD_STACK, 0x50F00,
                                    record, mutyx_thread_start);
    if (thread_id < 0) {
        record->valid = 0;
        return -1;
    }
#endif
    __atomic_store_n(&record->valid, 1, __ATOMIC_RELEASE);
    return index + 1;
}

void mutyx_thread_validate_arguments(const void *arguments, i64 expected,
                                    const char *task_name) {
    if (arguments == MUTYX_NULL)
        rt_fail("MutyX runtime error MTX4002: threads.spawn expects a list of arguments.");
    i64 actual = mutyx_list_len(arguments);
    if (expected < 0 || actual == expected) return;
    const char *prefix = "MutyX runtime error MTX4011: threads.spawn: task '";
    const char *middle = "' takes ";
    const char *between = " argument(s), but ";
    const char *suffix = " were given.\n";
    rt_error(prefix, s_len(prefix));
    rt_error_text(task_name);
    rt_error(middle, s_len(middle));
    rt_error_text(mutyx_i64_to_text(expected));
    rt_error(between, s_len(between));
    rt_error_text(mutyx_i64_to_text(actual));
    rt_error(suffix, s_len(suffix));
    os_exit(1);
}

void mutyx_thread_argument_type_fail(const char *task_name, i64 argument_index,
                                     const char *expected, const char *actual) {
    const char *prefix = "MutyX runtime error MTX4011: threads.spawn: argument ";
    const char *middle = " of '";
    const char *must_be = "' must be ";
    const char *got = ", but got ";
    rt_error(prefix, s_len(prefix));
    rt_error_text(mutyx_i64_to_text(argument_index + 1));
    rt_error(middle, s_len(middle));
    rt_error_text(task_name);
    rt_error(must_be, s_len(must_be));
    rt_error_text(expected);
    rt_error(got, s_len(got));
    rt_error_text(actual);
    rt_error(".\n", 2);
    os_exit(1);
}

static mutyx_thread_record *mutyx_thread_require(i64 handle) {
    i64 count = __atomic_load_n(&g_thread_count, __ATOMIC_ACQUIRE);
    if (handle <= 0 || handle > count || handle > MUTYX_THREAD_LIMIT) {
        const char *prefix = "MutyX runtime error MTX4011: threads: ";
        char *number = mutyx_i64_to_text(handle);
        rt_error(prefix, s_len(prefix));
        rt_error_text(number);
        const char *suffix = " is not a live thread handle.\n";
        rt_error(suffix, s_len(suffix));
        os_exit(1);
    }
    mutyx_thread_record *record = &g_threads[handle - 1];
    if (!__atomic_load_n(&record->valid, __ATOMIC_ACQUIRE)) {
        const char *prefix = "MutyX runtime error MTX4011: threads: ";
        char *number = mutyx_i64_to_text(handle);
        rt_error(prefix, s_len(prefix));
        rt_error_text(number);
        const char *suffix = " is not a live thread handle.\n";
        rt_error(suffix, s_len(suffix));
        os_exit(1);
    }
    return record;
}

static __attribute__((noreturn)) void mutyx_thread_join_type_fail(
    mutyx_thread_record *record, const char *function, const char *expected) {
    const char *prefix = "MutyX runtime error MTX4002: ";
    const char *middle = ": the task returned ";
    const char *suffix = ", not ";
    rt_error(prefix, s_len(prefix));
    rt_error_text(function);
    rt_error(middle, s_len(middle));
    rt_error_text(record->result_type_name ? record->result_type_name : "Void");
    rt_error(suffix, s_len(suffix));
    rt_error_text(expected);
    rt_error(".\n", 2);
    os_exit(1);
}

i64 mutyx_thread_done(i64 handle) {
    mutyx_thread_record *record = mutyx_thread_require(handle);
    return __atomic_load_n(&record->done, __ATOMIC_ACQUIRE) != 0;
}

void mutyx_thread_wait(i64 handle) {
    mutyx_thread_record *record = mutyx_thread_require(handle);
#if defined(_WIN32)
    WaitForSingleObject(record->native_handle, 0xFFFFFFFFu);
#else
    while (!__atomic_load_n(&record->done, __ATOMIC_ACQUIRE)) os_sleep(1);
#endif
    if (record->error_message != MUTYX_NULL) {
        const char *prefix = "MutyX runtime error ";
        const char *middle = ": thread ";
        const char *suffix = " failed: ";
        rt_error(prefix, s_len(prefix));
        rt_error_text(record->error_code);
        rt_error(middle, s_len(middle));
        rt_error_text(mutyx_i64_to_text(handle));
        rt_error(suffix, s_len(suffix));
        rt_error_text(record->error_message);
        rt_error("\n", 1);
        os_exit(1);
    }
}

i64 mutyx_thread_join_result(i64 handle, i64 expected_kind) {
    mutyx_thread_wait(handle);
    mutyx_thread_record *record = mutyx_thread_require(handle);
    if (record->result_kind != expected_kind) {
        const char *function = expected_kind == 0 ? "threads.join_number" :
                               expected_kind == 2 ? "threads.join_text" :
                               "threads.join_boolean";
        const char *expected = expected_kind == 0 ? "Number" :
                               expected_kind == 2 ? "Text" : "Boolean";
        mutyx_thread_join_type_fail(record, function, expected);
    }
    return record->result;
}

i64 mutyx_thread_join_decimal(i64 handle) {
    mutyx_thread_wait(handle);
    mutyx_thread_record *record = mutyx_thread_require(handle);
    if (record->result_kind == 1) return record->result;
    if (record->result_kind == 0) {
        union { double decimal; i64 bits; } converted;
        converted.decimal = (double)record->result;
        return converted.bits;
    }
    mutyx_thread_join_type_fail(record, "threads.join_decimal", "Decimal");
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
    mutyx_thread_record *record = mutyx_thread_current();
    if (record != MUTYX_NULL) mutyx_thread_abort(record, message);
    rt_error(message, s_len(message));
    rt_error("\n", 1);
    os_exit(1);
}

/* The same failure with the offending path appended.  "Cannot open file" alone
   is a puzzle; "Cannot open file: doom1.wad" is an answer.  Managed mode has
   always named the file, so this keeps the two modes readable the same way. */
static __attribute__((noreturn)) void rt_fail_path(const char *message, const char *path) {
    rt_error(message, s_len(message));
    rt_error_text(path);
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
    rt_error_text(message);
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

static double mutyx_abs_f64(double value) { return value < 0.0 ? -value : value; }

static double mutyx_ln_positive(double value) {
    union { double decimal; u64 bits; } representation;
    representation.decimal = value;
    i64 exponent = (i64)((representation.bits >> 52) & 0x7FFu) - 1023;
    if (((representation.bits >> 52) & 0x7FFu) == 0) {
        value *= 4503599627370496.0;  /* 2^52: normalize a subnormal */
        representation.decimal = value;
        exponent = (i64)((representation.bits >> 52) & 0x7FFu) - 1023 - 52;
    }
    representation.bits = (representation.bits & 0x000FFFFFFFFFFFFFULL) |
                          0x3FF0000000000000ULL;
    double mantissa = representation.decimal;
    const double sqrt_two = 1.4142135623730950488;
    if (mantissa > sqrt_two) { mantissa *= 0.5; exponent++; }
    double z = (mantissa - 1.0) / (mantissa + 1.0);
    double z2 = z * z;
    double term = z;
    double sum = z;
    for (i32 denominator = 3; denominator <= 99; denominator += 2) {
        term *= z2;
        sum += term / (double)denominator;
    }
    return 2.0 * sum + (double)exponent * 0.69314718055994530942;
}

static double mutyx_exp_f64(double value) {
    const double ln_two = 0.69314718055994530942;
    if (value > 709.78271289338397) {
        rt_fail("MutyX runtime error MTX4010: math.pow result is not a finite Decimal");
    }
    if (value < -745.1332191019411) return 0.0;
    i64 exponent = (i64)(value / ln_two);
    double remainder = value - (double)exponent * ln_two;
    if (remainder > ln_two * 0.5) { exponent++; remainder -= ln_two; }
    else if (remainder < -ln_two * 0.5) { exponent--; remainder += ln_two; }
    double term = 1.0;
    double sum = 1.0;
    for (i32 index = 1; index <= 36; index++) {
        term *= remainder / (double)index;
        sum += term;
    }
    if (exponent > 0) {
        for (i64 index = 0; index < exponent; index++) {
            if (sum > 8.9884656743115795386e307) {
                rt_fail("MutyX runtime error MTX4010: math.pow result is not a finite Decimal");
            }
            sum *= 2.0;
        }
    } else {
        for (i64 index = 0; index > exponent; index--) sum *= 0.5;
    }
    return sum;
}

double mutyx_pow(double base, double exponent) {
    if (base != base || exponent != exponent ||
        base > 1.7976931348623157e308 || base < -1.7976931348623157e308 ||
        exponent > 1.7976931348623157e308 || exponent < -1.7976931348623157e308) {
        rt_fail("MutyX runtime error MTX4010: math.pow result is not a finite Decimal");
    }
    if (exponent == 0.0 || base == 1.0) return 1.0;
    if (base == 0.0) {
        if (exponent < 0.0) {
            rt_fail("MutyX runtime error MTX4010: math.pow result is not a finite Decimal");
        }
        return 0.0;
    }
    i32 negative = base < 0.0;
    double magnitude = mutyx_abs_f64(base);
    i32 odd = 0;
    if (negative) {
        if (mutyx_abs_f64(exponent) > 9007199254740991.0) {
            odd = 0;
        } else {
            i64 integer = (i64)exponent;
            if ((double)integer != exponent) {
                rt_fail("MutyX runtime error MTX4010: math.pow result is not a finite Decimal");
            }
            odd = (integer & 1) != 0;
        }
    }
    double value = mutyx_exp_f64(exponent * mutyx_ln_positive(magnitude));
    return negative && odd ? -value : value;
}

i64 mutyx_float_bits(double value) {
    union {
        double decimal;
        i64 bits;
    } representation;
    representation.decimal = value;
    return representation.bits;
}

double mutyx_bits_float(i64 bits) {
    union {
        double decimal;
        i64 bits;
    } representation;
    representation.bits = bits;
    return representation.decimal;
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

i64 mutyx_now(void) {
    i64 milliseconds = os_millis();
    i64 seconds = milliseconds / 1000;
    if (milliseconds < 0 && milliseconds % 1000 != 0) seconds--;
    return seconds;
}

static i64 mutyx_floor_div(i64 value, i64 divisor) {
    i64 quotient = value / divisor;
    if (value % divisor < 0) quotient--;
    return quotient;
}

/* Howard Hinnant's civil-from-days conversion, with days relative to 1970. */
static void mutyx_civil_from_days(i64 days, i64 *year, i64 *month, i64 *day) {
    days += 719468;
    i64 era = mutyx_floor_div(days, 146097);
    i64 day_of_era = days - era * 146097;
    i64 year_of_era = (day_of_era - day_of_era / 1460 +
                       day_of_era / 36524 - day_of_era / 146096) / 365;
    i64 y = year_of_era + era * 400;
    i64 day_of_year = day_of_era - (365 * year_of_era +
                        year_of_era / 4 - year_of_era / 100);
    i64 month_prime = (5 * day_of_year + 2) / 153;
    i64 d = day_of_year - (153 * month_prime + 2) / 5 + 1;
    i64 m = month_prime + (month_prime < 10 ? 3 : -9);
    y += m <= 2;
    *year = y;
    *month = m;
    *day = d;
}

static i32 mutyx_append_two_digits(char *output, i32 position, i64 value) {
    output[position++] = (char)('0' + value / 10);
    output[position++] = (char)('0' + value % 10);
    return position;
}

static i32 mutyx_append_four_digits(char *output, i32 position, i64 value) {
    output[position++] = (char)('0' + value / 1000 % 10);
    output[position++] = (char)('0' + value / 100 % 10);
    output[position++] = (char)('0' + value / 10 % 10);
    output[position++] = (char)('0' + value % 10);
    return position;
}

static char *mutyx_iso8601_unchecked(i64 timestamp) {
    i64 days = mutyx_floor_div(timestamp, 86400);
    i64 seconds_in_day = timestamp - days * 86400;
    i64 year, month, day;
    mutyx_civil_from_days(days, &year, &month, &day);
    char *output = (char *)mutyx_alloc(26);
    i32 position = 0;
    position = mutyx_append_four_digits(output, position, year);
    output[position++] = '-';
    position = mutyx_append_two_digits(output, position, month);
    output[position++] = '-';
    position = mutyx_append_two_digits(output, position, day);
    output[position++] = 'T';
    position = mutyx_append_two_digits(output, position, seconds_in_day / 3600);
    output[position++] = ':';
    position = mutyx_append_two_digits(output, position, seconds_in_day / 60 % 60);
    output[position++] = ':';
    position = mutyx_append_two_digits(output, position, seconds_in_day % 60);
    output[position++] = '+';
    output[position++] = '0';
    output[position++] = '0';
    output[position++] = ':';
    output[position++] = '0';
    output[position++] = '0';
    output[position] = 0;
    return output;
}

char *mutyx_iso8601(i64 timestamp) {
    if (timestamp < -62135596800LL || timestamp > 253402300799LL) {
        rt_fail("MutyX runtime error MTX4011: time.iso8601 needs a timestamp the calendar can represent.");
    }
    return mutyx_iso8601_unchecked(timestamp);
}

void mutyx_sleep(i64 milliseconds) { os_sleep(milliseconds); }

__attribute__((noreturn)) void mutyx_exit(i64 code) {
    os_exit((i32)code);
}

static u32 mutyx_mt_state[624];
static i32 mutyx_mt_index = 624;
static i32 mutyx_mt_ready = 0;

static void mutyx_mt_seed_words(const u32 *key, u32 key_length) {
    mutyx_mt_state[0] = 19650218u;
    for (u32 index = 1; index < 624; index++) {
        u32 previous = mutyx_mt_state[index - 1];
        mutyx_mt_state[index] = 1812433253u * (previous ^ (previous >> 30)) + index;
    }
    u32 i = 1;
    u32 j = 0;
    u32 rounds = 624 > key_length ? 624 : key_length;
    for (u32 round = 0; round < rounds; round++) {
        u32 previous = mutyx_mt_state[i - 1];
        mutyx_mt_state[i] = (mutyx_mt_state[i] ^
            ((previous ^ (previous >> 30)) * 1664525u)) + key[j] + j;
        i++;
        j++;
        if (i >= 624) { mutyx_mt_state[0] = mutyx_mt_state[623]; i = 1; }
        if (j >= key_length) j = 0;
    }
    for (u32 round = 0; round < 623; round++) {
        u32 previous = mutyx_mt_state[i - 1];
        mutyx_mt_state[i] = (mutyx_mt_state[i] ^
            ((previous ^ (previous >> 30)) * 1566083941u)) - i;
        i++;
        if (i >= 624) { mutyx_mt_state[0] = mutyx_mt_state[623]; i = 1; }
    }
    mutyx_mt_state[0] = 0x80000000u;
    mutyx_mt_index = 624;
    mutyx_mt_ready = 1;
}

void mutyx_random_seed(i64 seed) {
    u64 magnitude = seed < 0 ? (u64)(-(seed + 1)) + 1u : (u64)seed;
    u32 key[2];
    key[0] = (u32)magnitude;
    key[1] = (u32)(magnitude >> 32);
    mutyx_mt_seed_words(key, key[1] == 0 ? 1 : 2);
}

static u32 mutyx_mt_next(void) {
    if (!mutyx_mt_ready) {
        u64 seed = (u64)os_millis() ^ (u64)(u64)mutyx_mt_state;
        mutyx_random_seed((i64)seed);
    }
    if (mutyx_mt_index >= 624) {
        for (u32 index = 0; index < 624; index++) {
            u32 next = (index + 1) % 624;
            u32 mix = (mutyx_mt_state[index] & 0x80000000u) |
                      (mutyx_mt_state[next] & 0x7FFFFFFFu);
            mutyx_mt_state[index] = mutyx_mt_state[(index + 397) % 624] ^
                (mix >> 1) ^ ((mix & 1u) ? 0x9908B0DFu : 0u);
        }
        mutyx_mt_index = 0;
    }
    u32 value = mutyx_mt_state[mutyx_mt_index++];
    value ^= value >> 11;
    value ^= (value << 7) & 0x9D2C5680u;
    value ^= (value << 15) & 0xEFC60000u;
    value ^= value >> 18;
    return value;
}

static u64 mutyx_mt_bits(u32 count) {
    if (count == 0) return 0;
    if (count <= 32) return (u64)(mutyx_mt_next() >> (32 - count));
    u32 high_count = count - 32;
    u64 low = mutyx_mt_next();
    u64 high = high_count == 32 ? (u64)mutyx_mt_next()
                                : (u64)(mutyx_mt_next() >> (32 - high_count));
    return low | (high << 32);
}

static u32 mutyx_u64_bit_length(u64 value) {
    u32 bits = 0;
    while (value != 0) { bits++; value >>= 1; }
    return bits;
}

i64 mutyx_random_int(i64 low, i64 high) {
    if (low > high) {
        rt_fail("MutyX runtime error MTX4011: random.int requires low <= high.");
    }
    u64 span = (u64)high - (u64)low + 1u;
    if (span == 0) {
        for (;;) {
            u64 low_bits = (u64)mutyx_mt_next();
            low_bits |= (u64)mutyx_mt_next() << 32;
            u32 high_bit = mutyx_mt_next() >> 31;
            if (high_bit == 0) return (i64)((u64)low + low_bits);
        }
    }
    u32 bits = mutyx_u64_bit_length(span);
    for (;;) {
        u64 value = mutyx_mt_bits(bits);
        if (value < span) return (i64)((u64)low + value);
    }
}

double mutyx_random_decimal(void) {
    u64 high = (u64)(mutyx_mt_next() >> 5);
    u64 low = (u64)(mutyx_mt_next() >> 6);
    return (high * 67108864.0 + low) / 9007199254740992.0;
}

i32 mutyx_random_bool(void) { return mutyx_random_decimal() < 0.5 ? 1 : 0; }

i32 mutyx_is_console(void) { return os_is_console(); }
i32 mutyx_is_stdout_console(void) { return os_is_stdout_console(); }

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

/* Environment variables are obtained from the process block on Windows and
   from envp captured by the ELF entry point. */
#if !defined(_WIN32)
static char **process_envp = MUTYX_NULL;
#endif
static char *text_copy(const char *source, u64 length);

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
    if (process_envp == MUTYX_NULL) return g_no_key;
    u64 name_length = s_len(name);
    for (i64 index = 0; process_envp[index] != MUTYX_NULL; index++) {
        const char *entry = process_envp[index];
        u64 at = 0;
        while (at < name_length && entry[at] == name[at]) at++;
        if (at == name_length && entry[at] == '=') {
            const char *value = entry + at + 1;
            return text_copy(value, s_len(value));
        }
    }
    return g_no_key;
#endif
}

char *mutyx_os(void) {
#if defined(_WIN32)
    return (char *)"Windows";
#elif defined(__FreeBSD__)
    return (char *)"FreeBSD";
#else
    return (char *)"Linux";
#endif
}

char *mutyx_arch(void) {
#if defined(_WIN64)
    return (char *)"AMD64";
#else
    return (char *)"x86_64";
#endif
}

char *mutyx_runtime_version(void) { return (char *)"MutyX VM 1.1"; }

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
        u64 needed = character == 0 ? 2 : 1;
        if (length + needed >= capacity) {
            char *grown = (char *)mutyx_alloc(capacity * 2);
            for (u64 index = 0; index < length; index++) {
                grown[index] = buffer[index];
            }
            buffer = grown;
            capacity *= 2;
        }
        if (character == 0) {
            buffer[length++] = (char)0xC0;
            buffer[length++] = (char)0x80;
        } else {
            buffer[length++] = (char)character;
        }
    }
    while (length > 0 && buffer[length - 1] == '\r') length--;
    buffer[length] = 0;
    return buffer;
}

/* ------------------------------------------------------------------ */
/* Output                                                              */
/* ------------------------------------------------------------------ */
void mutyx_write_text(const char *text) { rt_text(text); }

void mutyx_write_error(const char *text) { rt_error_text(text); }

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

char *mutyx_text_repeat(const char *text, i64 count) {
    u64 length = s_len(text);
    u64 characters = utf8_count(text);
    if (count < 0) {
        rt_fail("MutyX runtime error MTX4011: text.repeat requires a non-negative count.");
    }
    if (characters != 0 && (u64)count > 10000000u / characters) {
        rt_fail("MutyX runtime error MTX4011: text.repeat would allocate more than 10,000,000 characters.");
    }
    u64 total = length * (u64)count;
    char *result = (char *)mutyx_alloc(total + 1);
    for (u64 index = 0; index < total; index++) result[index] = text[index % length];
    result[total] = 0;
    return result;
}

/* ASCII case conversion. UTF-8 bytes outside ASCII are preserved; the native
   backend's language-level case mapping remains limited to ASCII. */
char *mutyx_text_lower(const char *text) {
    u64 length = s_len(text);
    char *result = (char *)mutyx_alloc(length + 1);
    for (u64 index = 0; index < length; index++) {
        char value = text[index];
        if (value >= 'A' && value <= 'Z') value = (char)(value + ('a' - 'A'));
        result[index] = value;
    }
    result[length] = 0;
    return result;
}

char *mutyx_text_upper(const char *text) {
    u64 length = s_len(text);
    char *result = (char *)mutyx_alloc(length + 1);
    for (u64 index = 0; index < length; index++) {
        char value = text[index];
        if (value >= 'a' && value <= 'z') value = (char)(value - ('a' - 'A'));
        result[index] = value;
    }
    result[length] = 0;
    return result;
}

char *mutyx_text_replace(const char *text, const char *old, const char *replacement) {
    u64 text_length = s_len(text);
    u64 old_length = s_len(old);
    u64 replacement_length = s_len(replacement);
    if (old_length == 0) {
        rt_fail("MutyX runtime error MTX4011: text.replace does not accept an empty search text.");
    }
    u64 matches = 0;
    for (u64 index = 0; index + old_length <= text_length;) {
        u64 offset = 0;
        while (offset < old_length && text[index + offset] == old[offset]) offset++;
        if (offset == old_length) {
            matches++;
            index += old_length;
        } else {
            index++;
        }
    }
    u64 result_length;
    if (replacement_length >= old_length) {
        u64 growth = replacement_length - old_length;
        if (growth != 0 && matches > ((u64)-1 - text_length) / growth) {
            rt_fail("MutyX runtime error MTX4011: text.replace result is too large.");
        }
        result_length = text_length + matches * growth;
    } else {
        result_length = text_length - matches * (old_length - replacement_length);
    }
    char *result = (char *)mutyx_alloc(result_length + 1);
    u64 source = 0;
    u64 target = 0;
    while (source < text_length) {
        u64 offset = 0;
        while (offset < old_length && source + offset < text_length &&
               text[source + offset] == old[offset]) offset++;
        if (offset == old_length) {
            for (u64 index = 0; index < replacement_length; index++) {
                result[target++] = replacement[index];
            }
            source += old_length;
        } else {
            result[target++] = text[source++];
        }
    }
    result[target] = 0;
    return result;
}

i64 mutyx_text_cmp(const char *left, const char *right) {
    u64 left_bytes = s_len(left), right_bytes = s_len(right);
    u64 left_at = 0, right_at = 0;
    while (left_at < left_bytes && right_at < right_bytes) {
        u32 left_code = utf8_code(left, left_at);
        u32 right_code = utf8_code(right, right_at);
        if (left_code != right_code) return (i64)left_code - (i64)right_code;
        left_at += utf8_width(left, left_at);
        right_at += utf8_width(right, right_at);
    }
    return (left_at < left_bytes) - (right_at < right_bytes);
}

i64 mutyx_text_len(const char *text) { return (i64)utf8_count(text); }

static char *text_copy(const char *source, u64 length) {
    char *result = (char *)mutyx_alloc(length + 1);
    for (u64 index = 0; index < length; index++) result[index] = source[index];
    result[length] = 0;
    return result;
}

static i32 is_unicode_space(u32 code) {
    return (code >= 0x09u && code <= 0x0Du) ||
           (code >= 0x1Cu && code <= 0x20u) || code == 0x85u ||
           code == 0xA0u || code == 0x1680u ||
           (code >= 0x2000u && code <= 0x200Au) ||
           code == 0x2028u || code == 0x2029u || code == 0x202Fu ||
           code == 0x205Fu || code == 0x3000u;
}

static i32 is_space(char character) {
    return character == ' ' || character == '\t' ||
           character == '\n' || character == '\r';
}

i64 mutyx_text_code_at(const char *text, i64 index) {
    u64 length = utf8_count(text);
    if (index < 0 || (u64)index >= length) {
        rt_fail("MutyX runtime error MTX4009: Text index out of range");
    }
    return (i64)utf8_code_at(text, (u64)index);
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
    u64 length = utf8_count(text);
    u64 start = 0, end = length;
    while (start < end && is_unicode_space(utf8_code_at(text, start))) start++;
    while (end > start && is_unicode_space(utf8_code_at(text, end - 1))) end--;
    u64 byte_start = utf8_offset(text, start);
    u64 byte_end = utf8_offset(text, end);
    return text_copy(text + byte_start, byte_end - byte_start);
}

char *mutyx_text_char_at(const char *text, i64 index) {
    u64 length = utf8_count(text);
    if (index < 0 || (u64)index >= length) {
        rt_fail("MutyX runtime error MTX4009: Text index out of range");
    }
    u64 start = utf8_offset(text, (u64)index);
    u64 end = start + utf8_width(text, start);
    return text_copy(text + start, end - start);
}

char *mutyx_text_slice(const char *text, i64 start, i64 end) {
    u64 length = utf8_count(text);
    if (start < 0 || end < start || (u64)end > length) {
        rt_fail("MutyX runtime error MTX4009: Text slice range is invalid");
    }
    u64 byte_start = utf8_offset(text, (u64)start);
    u64 byte_end = utf8_offset(text, (u64)end);
    return text_copy(text + byte_start, byte_end - byte_start);
}

i64 mutyx_text_index_of(const char *text, const char *needle) {
    u64 needle_length = s_len(needle);
    if (needle_length == 0) return 0;
    u64 text_length = s_len(text);
    for (u64 byte_index = 0, index = 0; byte_index < text_length; index++) {
        u64 offset = 0;
        while (offset < needle_length && byte_index + offset < text_length &&
               text[byte_index + offset] == needle[offset]) {
            offset++;
        }
        if (offset == needle_length) return (i64)index;
        byte_index += utf8_width(text, byte_index);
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
    i64 exponent = 0;
    i32 exponent_negative = 0;
    if (*text == 'e' || *text == 'E') {
        text++;
        if (*text == '-') { exponent_negative = 1; text++; }
        else if (*text == '+') { text++; }
        i32 exponent_digits = 0;
        while (*text >= '0' && *text <= '9') {
            if (exponent < 100000) exponent = exponent * 10 + (*text - '0');
            exponent_digits = 1;
            text++;
        }
        if (!exponent_digits)
            rt_fail("MutyX runtime error MTX4007: cannot convert Text to Decimal");
    }
    while (is_space(*text)) text++;
    if (!digits || *text != 0) {
        rt_fail("MutyX runtime error MTX4007: cannot convert Text to Decimal");
    }
    if (exponent_negative) {
        while (exponent > 0 && value != 0.0) { value *= 0.1; exponent--; }
    } else {
        while (exponent > 0) { value *= 10.0; exponent--; }
    }
    if (value != value || value > 1.7976931348623157e308)
        rt_fail("MutyX runtime error MTX4010: core.to_decimal result is not finite");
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

/* POSIX process arguments are captured from the initial stack in `_start`.
   Windows reads the wide process command line through CommandLineToArgvW. */
#if !defined(_WIN32)
static i64 process_argc = 0;
static char **process_argv = MUTYX_NULL;
#endif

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

void *mutyx_list_clone(const void *handle) {
    const mutyx_list *source = (const mutyx_list *)handle;
    mutyx_list *copy = list_reserve(source->length, source->kind);
    copy->length = source->length;
    for (i64 index = 0; index < source->length; index++)
        copy->items[index] = source->items[index];
    return copy;
}

void *mutyx_list_data(void *handle) {
    return ((mutyx_list *)handle)->items;
}

void *mutyx_list_clone_with(const void *handle, void *(*clone)(void *)) {
    mutyx_list *copy = (mutyx_list *)mutyx_list_clone(handle);
    if (copy->kind != 4 || clone == MUTYX_NULL)
        rt_fail("MutyX runtime error MTX4011: invalid structure-list clone request");
    for (i64 index = 0; index < copy->length; index++)
        copy->items[index] = (i64)clone((void *)copy->items[index]);
    return copy;
}

i64 mutyx_list_len(const void *handle) {
    return ((const mutyx_list *)handle)->length;
}

void mutyx_list_clear(void *handle) {
    ((mutyx_list *)handle)->length = 0;
}

i32 mutyx_list_is_empty(const void *handle) {
    return ((const mutyx_list *)handle)->length == 0;
}

static i32 number_decimal_equal(i64 number, double decimal) {
    /* Do not round the integer through double: adjacent Numbers above 2^53
       otherwise collapse to the same floating-point value. */
    if (!(decimal >= -9223372036854775808.0 &&
          decimal < 9223372036854775808.0)) return 0;
    i64 whole = (i64)decimal;
    return whole == number && (double)whole == decimal;
}

static i32 list_element_equal(i64 left_kind, i64 left,
                              i64 right_kind, i64 right) {
    if (left_kind == 0 && right_kind == 0) return left == right;
    if (left_kind == 1 && right_kind == 1) {
        union { i64 bits; double value; } a, b;
        a.bits = left;
        b.bits = right;
        return a.value == b.value;
    }
    if (left_kind == 0 && right_kind == 1) {
        union { i64 bits; double value; } b;
        b.bits = right;
        return number_decimal_equal(left, b.value);
    }
    if (left_kind == 1 && right_kind == 0) {
        union { i64 bits; double value; } a;
        a.bits = left;
        return number_decimal_equal(right, a.value);
    }
    /* Keep Boolean separate from Number, as the managed builtin does. */
    if (left_kind != right_kind) return 0;
    if (left_kind == 2) {
        return mutyx_text_cmp((const char *)(u64)left,
                              (const char *)(u64)right) == 0;
    }
    if (left_kind == 3 || left_kind == 4) return left == right;
    return 0;
}

i32 mutyx_list_contains(const void *handle, i64 value, i64 value_kind) {
    const mutyx_list *list = (const mutyx_list *)handle;
    for (i64 index = 0; index < list->length; index++) {
        if (list_element_equal(list->kind, list->items[index],
                               value_kind, value)) return 1;
    }
    return 0;
}

i64 mutyx_list_index_of(const void *handle, i64 value, i64 value_kind) {
    const mutyx_list *list = (const mutyx_list *)handle;
    for (i64 index = 0; index < list->length; index++) {
        if (list_element_equal(list->kind, list->items[index],
                               value_kind, value)) return index;
    }
    return -1;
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

void mutyx_list_sort_text(void *handle) {
    mutyx_list *list = (mutyx_list *)handle;
    i64 count = list->length;
    if (count < 2) return;
    i64 *scratch = (i64 *)mutyx_alloc((u64)count * sizeof(i64));
    i64 *source = list->items;
    i64 *target = scratch;
    for (i64 width = 1; width < count; width *= 2) {
        for (i64 start = 0; start < count; start += width * 2) {
            i64 middle = start + width;
            i64 end = start + width * 2;
            if (middle > count) middle = count;
            if (end > count) end = count;
            i64 left = start;
            i64 right = middle;
            i64 at = start;
            while (left < middle && right < end) {
                const char *left_text = (const char *)(u64)source[left];
                const char *right_text = (const char *)(u64)source[right];
                if (mutyx_text_cmp(left_text, right_text) <= 0) {
                    target[at++] = source[left++];
                } else {
                    target[at++] = source[right++];
                }
            }
            while (left < middle) target[at++] = source[left++];
            while (right < end) target[at++] = source[right++];
        }
        i64 *swap = source;
        source = target;
        target = swap;
        if (width > count / 2) break;
    }
    if (source != list->items) {
        for (i64 index = 0; index < count; index++) {
            list->items[index] = source[index];
        }
    }
}

void mutyx_list_sort_numbers(void *handle) {
    mutyx_list *list = (mutyx_list *)handle;
    i64 count = list->length;
    if (count < 2) return;
    i64 *scratch = (i64 *)mutyx_alloc((u64)count * sizeof(i64));
    i64 *source = list->items;
    i64 *target = scratch;
    for (i64 width = 1; width < count; width *= 2) {
        for (i64 start = 0; start < count; start += width * 2) {
            i64 middle = start + width;
            i64 end = start + width * 2;
            if (middle > count) middle = count;
            if (end > count) end = count;
            i64 left = start, right = middle, at = start;
            while (left < middle && right < end) {
                if (source[left] <= source[right]) target[at++] = source[left++];
                else target[at++] = source[right++];
            }
            while (left < middle) target[at++] = source[left++];
            while (right < end) target[at++] = source[right++];
        }
        i64 *swap = source;
        source = target;
        target = swap;
        if (width > count / 2) break;
    }
    if (source != list->items) {
        for (i64 index = 0; index < count; index++) list->items[index] = source[index];
    }
}

i64 mutyx_list_remove_at(void *handle, i64 index) {
    mutyx_list *list = (mutyx_list *)handle;
    if (index < 0 || index >= list->length) {
        rt_fail("MutyX runtime error MTX4013: collections.remove_at index out of range");
    }
    i64 removed = list->items[index];
    for (i64 at = index; at + 1 < list->length; at++) {
        list->items[at] = list->items[at + 1];
    }
    list->length--;
    return removed;
}

void mutyx_list_insert(void *handle, i64 index, i64 value) {
    mutyx_list *list = (mutyx_list *)handle;
    if (index < 0 || index > list->length) {
        rt_fail("MutyX runtime error MTX4013: collections.insert index out of range");
    }
    if (list->length >= list->capacity) {
        i64 capacity = list->capacity * 2;
        i64 *items = (i64 *)mutyx_alloc((u64)capacity * sizeof(i64));
        for (i64 at = 0; at < list->length; at++) items[at] = list->items[at];
        list->items = items;
        list->capacity = capacity;
    }
    for (i64 at = list->length; at > index; at--) {
        list->items[at] = list->items[at - 1];
    }
    list->items[index] = value;
    list->length++;
}

void mutyx_list_reverse(void *handle) {
    mutyx_list *list = (mutyx_list *)handle;
    for (i64 left = 0, right = list->length - 1; left < right; left++, right--) {
        i64 value = list->items[left];
        list->items[left] = list->items[right];
        list->items[right] = value;
    }
}

void *mutyx_args(void) {
    mutyx_list *arguments = (mutyx_list *)mutyx_list_new(0, 2);
#if defined(_WIN32)
    i32 count = 0;
    unsigned short **wide_arguments =
        CommandLineToArgvW(GetCommandLineW(), &count);
    if (wide_arguments == MUTYX_NULL) return arguments;
    for (i32 index = 1; index < count; index++) {
        i32 bytes = WideCharToMultiByte(65001u, 0u, wide_arguments[index], -1,
                                        MUTYX_NULL, 0, MUTYX_NULL, MUTYX_NULL);
        if (bytes <= 0) continue;
        char *value = (char *)mutyx_alloc((u64)bytes);
        if (WideCharToMultiByte(65001u, 0u, wide_arguments[index], -1, value,
                                bytes, MUTYX_NULL, MUTYX_NULL) <= 0) {
            continue;
        }
        mutyx_list_push(arguments, (i64)(u64)value);
    }
    LocalFree(wide_arguments);
#else
    if (process_argv != MUTYX_NULL) {
        for (i64 index = 1; index < process_argc; index++) {
            const char *value = process_argv[index];
            mutyx_list_push(arguments,
                            (i64)(u64)text_copy(value, s_len(value)));
        }
    }
#endif
    return arguments;
}

static char *g_process_stdout = "";
static char *g_process_stderr = "";
static i32 g_process_started = 0;
char *mutyx_env(const char *name);

static void process_append(char **target, const char *chunk, i64 count) {
    if (count <= 0) return;
    u64 previous = s_len(*target);
    char *grown = (char *)mutyx_alloc(previous + (u64)count + 1);
    for (u64 at = 0; at < previous; at++) grown[at] = (*target)[at];
    for (i64 at = 0; at < count; at++) grown[previous + (u64)at] = chunk[at];
    grown[previous + (u64)count] = 0;
    *target = grown;
}

static i32 process_contains(const char *text, const char *needle) {
    u64 text_length = s_len(text), needle_length = s_len(needle);
    if (needle_length == 0) return 1;
    if (needle_length > text_length) return 0;
    for (u64 start = 0; start + needle_length <= text_length; start++) {
        u64 at = 0;
        while (at < needle_length && text[start + at] == needle[at]) at++;
        if (at == needle_length) return 1;
    }
    return 0;
}

#if defined(_WIN32)
static char *process_path_prefix(const char *executable) {
    u64 end = s_len(executable), cut = 0;
    for (u64 at = 0; at < end; at++) {
        if (executable[at] == '\\' || executable[at] == '/' ||
            executable[at] == ':') cut = at + 1;
    }
    if (cut == 0) return MUTYX_NULL;
    i32 drive_root = cut == 3 && executable[1] == ':' &&
        (executable[2] == '\\' || executable[2] == '/');
    if (cut > 1 && !drive_root &&
        (executable[cut - 1] == '\\' || executable[cut - 1] == '/')) {
        cut--;
    }
    char *directory = text_copy(executable, cut);
    char *old_path = mutyx_env("PATH");
    u64 directory_length = s_len(directory), old_length = s_len(old_path);
    char *combined = (char *)mutyx_alloc(directory_length + (old_length ? 1 : 0) + old_length + 1);
    for (u64 at = 0; at < directory_length; at++) combined[at] = directory[at];
    u64 at = directory_length;
    if (old_length) combined[at++] = ';';
    for (u64 index = 0; index < old_length; index++) combined[at++] = old_path[index];
    combined[at] = 0;
    return combined;
}

static void process_append_quoted(char *output, u64 *position,
                                  const char *value) {
    u64 slashes = 0;
    output[(*position)++] = '"';
    for (u64 at = 0; value[at] != 0; at++) {
        if (value[at] == '\\') {
            slashes++;
            continue;
        }
        if (value[at] == '"') {
            for (u64 count = 0; count < slashes * 2 + 1; count++) {
                output[(*position)++] = '\\';
            }
            output[(*position)++] = '"';
        } else {
            for (u64 count = 0; count < slashes; count++) {
                output[(*position)++] = '\\';
            }
            output[(*position)++] = value[at];
        }
        slashes = 0;
    }
    for (u64 count = 0; count < slashes * 2; count++) {
        output[(*position)++] = '\\';
    }
    output[(*position)++] = '"';
}

static i64 process_run_windows(const mutyx_list *arguments) {
    if (arguments->length <= 0 || arguments->kind != 2) return -1;
    u64 command_size = 2;
    for (i64 index = 0; index < arguments->length; index++) {
        const char *value = (const char *)(u64)arguments->items[index];
        u64 length = s_len(value);
        command_size += length * 2 + 4;
    }
    char *command_line = (char *)mutyx_alloc(command_size + 1);
    u64 command_at = 0;
    for (i64 index = 0; index < arguments->length; index++) {
        if (index > 0) command_line[command_at++] = ' ';
        process_append_quoted(command_line, &command_at,
                              (const char *)(u64)arguments->items[index]);
    }
    command_line[command_at] = 0;

    os_security_attributes security;
    security.length = (i32)sizeof(os_security_attributes);
    security.security_descriptor = MUTYX_NULL;
    security.inherit = 1;
    void *stdout_read = MUTYX_NULL, *stdout_write = MUTYX_NULL;
    void *stderr_read = MUTYX_NULL, *stderr_write = MUTYX_NULL;
    if (!CreatePipe(&stdout_read, &stdout_write, &security, 0) ||
        !CreatePipe(&stderr_read, &stderr_write, &security, 0)) {
        return -1;
    }
    SetHandleInformation(stdout_read, 1u, 0u);
    SetHandleInformation(stderr_read, 1u, 0u);
    os_startup_info_a startup = {0};
    os_process_information process = {0};
    startup.cb = (u32)sizeof(os_startup_info_a);
    startup.flags = 0x100u;
    startup.stdin_handle = GetStdHandle((ulong)-10);
    startup.stdout_handle = stdout_write;
    startup.stderr_handle = stderr_write;
    char *inherited_path = mutyx_env("PATH");
    char *child_path = process_path_prefix((const char *)(u64)arguments->items[0]);
    if (child_path != MUTYX_NULL) SetEnvironmentVariableA("PATH", child_path);
    if (!CreateProcessA(MUTYX_NULL, command_line, MUTYX_NULL, MUTYX_NULL,
                        1, 0, MUTYX_NULL, MUTYX_NULL, &startup, &process)) {
        if (child_path != MUTYX_NULL) {
            SetEnvironmentVariableA("PATH", inherited_path[0] ? inherited_path : MUTYX_NULL);
        }
        CloseHandle(stdout_read); CloseHandle(stdout_write);
        CloseHandle(stderr_read); CloseHandle(stderr_write);
        g_process_stderr = text_copy("CreateProcessA failed.", 22);
        return -1;
    }
    if (child_path != MUTYX_NULL) {
        SetEnvironmentVariableA("PATH", inherited_path[0] ? inherited_path : MUTYX_NULL);
    }
    g_process_started = 1;
    CloseHandle(stdout_write);
    CloseHandle(stderr_write);
    i32 process_done = 0;
    i32 stdout_done = 0;
    i32 stderr_done = 0;
    char *buffer = (char *)mutyx_alloc(4096);
    while (!process_done || !stdout_done || !stderr_done) {
        i32 made_progress = 0;
        ulong available = 0, received = 0;
        if (!stdout_done) {
            if (!PeekNamedPipe(stdout_read, MUTYX_NULL, 0, MUTYX_NULL,
                               &available, MUTYX_NULL)) {
                stdout_done = 1;
            } else if (available > 0) {
                ulong wanted = available > 4096 ? 4096 : available;
                if (ReadFile(stdout_read, buffer, wanted, &received, MUTYX_NULL) && received > 0) {
                    process_append(&g_process_stdout, buffer, (i64)received);
                    made_progress = 1;
                } else stdout_done = 1;
            }
        }
        available = 0; received = 0;
        if (!stderr_done) {
            if (!PeekNamedPipe(stderr_read, MUTYX_NULL, 0, MUTYX_NULL,
                               &available, MUTYX_NULL)) {
                stderr_done = 1;
            } else if (available > 0) {
                ulong wanted = available > 4096 ? 4096 : available;
                if (ReadFile(stderr_read, buffer, wanted, &received, MUTYX_NULL) && received > 0) {
                    process_append(&g_process_stderr, buffer, (i64)received);
                    made_progress = 1;
                } else stderr_done = 1;
            }
        }
        if (!process_done && WaitForSingleObject(process.process, 0) == 0) {
            process_done = 1;
        }
        if (process_done && stdout_done && stderr_done) break;
        if (!made_progress) Sleep(1);
    }
    u32 exit_code = 1;
    GetExitCodeProcess(process.process, &exit_code);
    CloseHandle(stdout_read); CloseHandle(stderr_read);
    CloseHandle(process.thread); CloseHandle(process.process);
    return (i64)exit_code;
}

static i64 process_run_until_windows(const mutyx_list *arguments,
                                    const char *marker, i64 timeout_ms) {
    if (arguments->length <= 0 || arguments->kind != 2 || timeout_ms < 0)
        return -1;
    u64 command_size = 2;
    for (i64 index = 0; index < arguments->length; index++)
        command_size += s_len((const char *)(u64)arguments->items[index]) * 2 + 4;
    char *command_line = (char *)mutyx_alloc(command_size + 1);
    u64 command_at = 0;
    for (i64 index = 0; index < arguments->length; index++) {
        if (index > 0) command_line[command_at++] = ' ';
        process_append_quoted(command_line, &command_at,
                              (const char *)(u64)arguments->items[index]);
    }
    command_line[command_at] = 0;
    os_security_attributes security = { (i32)sizeof(os_security_attributes), MUTYX_NULL, 1 };
    void *read_pipe = MUTYX_NULL, *write_pipe = MUTYX_NULL;
    if (!CreatePipe(&read_pipe, &write_pipe, &security, 0)) return -1;
    SetHandleInformation(read_pipe, 1u, 0u);
    os_startup_info_a startup = {0};
    os_process_information process = {0};
    startup.cb = (u32)sizeof(os_startup_info_a);
    startup.flags = 0x100u;
    startup.stdin_handle = GetStdHandle((ulong)-10);
    startup.stdout_handle = write_pipe;
    startup.stderr_handle = write_pipe;
    char *inherited_path = mutyx_env("PATH");
    char *child_path = process_path_prefix((const char *)(u64)arguments->items[0]);
    if (child_path != MUTYX_NULL) SetEnvironmentVariableA("PATH", child_path);
    if (!CreateProcessA(MUTYX_NULL, command_line, MUTYX_NULL, MUTYX_NULL,
                        1, 0, MUTYX_NULL, MUTYX_NULL, &startup, &process)) {
        if (child_path != MUTYX_NULL)
            SetEnvironmentVariableA("PATH", inherited_path[0] ? inherited_path : MUTYX_NULL);
        CloseHandle(read_pipe); CloseHandle(write_pipe);
        g_process_stderr = text_copy("CreateProcessA failed.", 22);
        return -1;
    }
    if (child_path != MUTYX_NULL)
        SetEnvironmentVariableA("PATH", inherited_path[0] ? inherited_path : MUTYX_NULL);
    g_process_started = 1;
    CloseHandle(write_pipe);
    i64 started_at = os_millis();
    i32 marker_seen = 0;
    i32 process_done = 0, pipe_done = 0, stopped = 0;
    char *buffer = (char *)mutyx_alloc(4096);
    while (!process_done || !pipe_done) {
        ulong available = 0, received = 0;
        if (!pipe_done) {
            if (!PeekNamedPipe(read_pipe, MUTYX_NULL, 0, MUTYX_NULL,
                               &available, MUTYX_NULL)) pipe_done = 1;
            else if (available > 0) {
                ulong wanted = available > sizeof(buffer) ? sizeof(buffer) : available;
                if (ReadFile(read_pipe, buffer, wanted, &received, MUTYX_NULL) && received > 0) {
                    process_append(&g_process_stdout, buffer, (i64)received);
                    if (marker[0] != 0 && process_contains(g_process_stdout, marker)) marker_seen = 1;
                } else pipe_done = 1;
            }
        }
        if (!process_done && WaitForSingleObject(process.process, 0) == 0) process_done = 1;
        if (marker_seen && !process_done) {
            TerminateProcess(process.process, 1);
            stopped = 1;
        } else if (!marker_seen && os_millis() - started_at >= timeout_ms) {
            if (!process_done) TerminateProcess(process.process, 1);
            stopped = 1;
        }
        if (process_done && pipe_done) {
            if (marker[0] == 0) marker_seen = 1;
            break;
        }
        if (stopped && process_done) break;
        if (available == 0) Sleep(1);
        if (stopped && WaitForSingleObject(process.process, 0) == 0) process_done = 1;
    }
    if (stopped) WaitForSingleObject(process.process, 5000);
    CloseHandle(read_pipe);
    CloseHandle(process.thread); CloseHandle(process.process);
    return marker_seen ? 0 : -1;
}
#else
struct process_pollfd { i32 descriptor; short events; short returned; };

static i64 process_exec_search(const char *name, char **arguments,
                               char **environment) {
    i32 has_slash = 0;
    for (u64 at = 0; name[at] != 0; at++) if (name[at] == '/') has_slash = 1;
    if (has_slash) return os_process_execve(name, arguments, environment);
    const char *search = MUTYX_NULL;
    if (environment != MUTYX_NULL) {
        for (i64 index = 0; environment[index] != MUTYX_NULL; index++) {
            const char *entry = environment[index];
            if (entry[0] == 'P' && entry[1] == 'A' && entry[2] == 'T' &&
                entry[3] == 'H' && entry[4] == '=') {
                search = entry + 5;
                break;
            }
        }
    }
    if (search == MUTYX_NULL) search = "/bin:/usr/bin";
    u64 name_length = s_len(name), start = 0, search_length = s_len(search);
    while (start <= search_length) {
        u64 end = start;
        while (end < search_length && search[end] != ':') end++;
        u64 directory_length = end - start;
        u64 slash = directory_length > 0 ? 1 : 0;
        char *candidate = (char *)mutyx_alloc(directory_length + slash + name_length + 1);
        u64 at = 0;
        for (u64 index = start; index < end; index++) candidate[at++] = search[index];
        if (slash) candidate[at++] = '/';
        for (u64 index = 0; index < name_length; index++) candidate[at++] = name[index];
        candidate[at] = 0;
        os_process_execve(candidate, arguments, environment);
        if (end == search_length) break;
        start = end + 1;
    }
    return -1;
}

static char **process_environment_for(const char *executable) {
    i32 has_slash = 0;
    u64 length = s_len(executable);
    for (u64 at = 0; at < length; at++) if (executable[at] == '/') has_slash = 1;
    if (!has_slash) return process_envp;

    u64 directory_end = 0;
    for (u64 at = 0; at < length; at++) if (executable[at] == '/') directory_end = at;
    char *directory = text_copy(executable, directory_end == 0 ? 1 : directory_end);
    u64 directory_length = s_len(directory), old_path_length = 0;
    i64 path_index = -1, count = 0;
    if (process_envp != MUTYX_NULL) {
        for (; process_envp[count] != MUTYX_NULL; count++) {
            const char *entry = process_envp[count];
            if (entry[0] == 'P' && entry[1] == 'A' && entry[2] == 'T' &&
                entry[3] == 'H' && entry[4] == '=') {
                path_index = count;
                old_path_length = s_len(entry + 5);
            }
        }
    }
    u64 path_length = directory_length + (old_path_length ? 1 : 0) + old_path_length;
    char *path_entry = (char *)mutyx_alloc(path_length + 6);
    const char prefix[] = "PATH=";
    for (u64 at = 0; at < 5; at++) path_entry[at] = prefix[at];
    u64 at = 5;
    for (u64 index = 0; index < directory_length; index++) path_entry[at++] = directory[index];
    if (old_path_length) path_entry[at++] = ':';
    if (path_index >= 0) {
        const char *old_path = process_envp[path_index] + 5;
        for (u64 index = 0; index < old_path_length; index++) path_entry[at++] = old_path[index];
    }
    path_entry[at] = 0;
    i64 extra = path_index < 0 ? 1 : 0;
    char **environment = (char **)mutyx_alloc((u64)(count + extra + 1) * sizeof(char *));
    i64 output = 0;
    for (i64 index = 0; index < count; index++) {
        if (index == path_index) continue;
        environment[output++] = process_envp[index];
    }
    environment[output++] = path_entry;
    environment[output] = MUTYX_NULL;
    return environment;
}

static i64 process_run_posix(const mutyx_list *arguments) {
    if (arguments->length <= 0 || arguments->kind != 2) return -1;
    char **argv = (char **)mutyx_alloc((u64)(arguments->length + 1) * sizeof(char *));
    for (i64 index = 0; index < arguments->length; index++) {
        argv[index] = (char *)(u64)arguments->items[index];
    }
    argv[arguments->length] = MUTYX_NULL;
    i32 stdout_pipe[2], stderr_pipe[2], exec_pipe[2];
    if (os_process_pipe(stdout_pipe) != 0) return -1;
    if (os_process_pipe(stderr_pipe) != 0) {
        os_close(stdout_pipe[0]); os_close(stdout_pipe[1]);
        return -1;
    }
    if (os_process_pipe(exec_pipe) != 0) {
        os_close(stdout_pipe[0]); os_close(stdout_pipe[1]);
        os_close(stderr_pipe[0]); os_close(stderr_pipe[1]);
        return -1;
    }
    if (os_process_cloexec(exec_pipe[1]) < 0) {
        os_close(stdout_pipe[0]); os_close(stdout_pipe[1]);
        os_close(stderr_pipe[0]); os_close(stderr_pipe[1]);
        os_close(exec_pipe[0]); os_close(exec_pipe[1]);
        return -1;
    }
    i64 child = os_process_fork();
    if (child < 0) {
        os_close(stdout_pipe[0]); os_close(stdout_pipe[1]);
        os_close(stderr_pipe[0]); os_close(stderr_pipe[1]);
        os_close(exec_pipe[0]); os_close(exec_pipe[1]);
        return -1;
    }
    if (child == 0) {
        os_close(exec_pipe[0]);
        os_close(stdout_pipe[0]); os_close(stderr_pipe[0]);
        os_process_dup2(stdout_pipe[1], 1);
        os_process_dup2(stderr_pipe[1], 2);
        os_close(stdout_pipe[1]); os_close(stderr_pipe[1]);
        process_exec_search(argv[0], argv, process_environment_for(argv[0]));
        os_write(exec_pipe[1], "execve failed\n", 14);
        os_exit(127);
    }
    os_close(exec_pipe[1]);
    char launch_error[16];
    i64 launch_bytes = os_read_handle(exec_pipe[0], launch_error, sizeof(launch_error));
    os_close(exec_pipe[0]);
    if (launch_bytes > 0) {
        process_append(&g_process_stderr, launch_error, launch_bytes);
        os_close(stdout_pipe[0]); os_close(stdout_pipe[1]);
        os_close(stderr_pipe[0]); os_close(stderr_pipe[1]);
        i32 launch_status = 0;
        os_process_wait(child, &launch_status, 0);
        return -1;
    }
    os_close(stdout_pipe[1]); os_close(stderr_pipe[1]);
    g_process_started = 1;
    struct process_pollfd pipes[2];
    pipes[0].descriptor = stdout_pipe[0]; pipes[0].events = 1; pipes[0].returned = 0;
    pipes[1].descriptor = stderr_pipe[0]; pipes[1].events = 1; pipes[1].returned = 0;
    i32 status = 0, child_done = 0;
    char buffer[4096];
    while (!child_done || pipes[0].descriptor >= 0 || pipes[1].descriptor >= 0) {
        i64 ready = os_syscall3(MUTYX_SYS_POLL, (i64)pipes, 2, 50);
        for (i32 index = 0; index < 2; index++) {
            if (pipes[index].descriptor < 0 ||
                !(pipes[index].returned & (1 | 8 | 16))) continue;
            i64 count = os_read(pipes[index].descriptor, buffer, sizeof(buffer));
            if (count > 0) {
                if (index == 0) process_append(&g_process_stdout, buffer, count);
                else process_append(&g_process_stderr, buffer, count);
            } else {
                os_close(pipes[index].descriptor);
                pipes[index].descriptor = -1;
            }
            pipes[index].returned = 0;
        }
        if (!child_done) {
            i64 waited = os_process_wait(child, &status, 1);
            if (waited == child) child_done = 1;
        }
        if (ready < 0 && pipes[0].descriptor < 0 && pipes[1].descriptor < 0) break;
    }
    if ((status & 0x7F) == 0) return (status >> 8) & 0xFF;
    return -(status & 0x7F);
}

static i64 process_run_until_posix(const mutyx_list *arguments,
                                   const char *marker, i64 timeout_ms) {
    if (arguments->length <= 0 || arguments->kind != 2 || timeout_ms < 0)
        return -1;
    char **argv = (char **)mutyx_alloc((u64)(arguments->length + 1) * sizeof(char *));
    for (i64 index = 0; index < arguments->length; index++)
        argv[index] = (char *)(u64)arguments->items[index];
    argv[arguments->length] = MUTYX_NULL;
    i32 output_pipe[2], exec_pipe[2];
    if (os_process_pipe(output_pipe) != 0 || os_process_pipe(exec_pipe) != 0)
        return -1;
    if (os_process_cloexec(exec_pipe[1]) < 0) return -1;
    i64 child = os_process_fork();
    if (child < 0) return -1;
    if (child == 0) {
        os_close(exec_pipe[0]); os_close(output_pipe[0]);
        os_process_dup2(output_pipe[1], 1);
        os_process_dup2(output_pipe[1], 2);
        os_close(output_pipe[1]);
        process_exec_search(argv[0], argv, process_environment_for(argv[0]));
        os_write(exec_pipe[1], "execve failed\n", 14);
        os_exit(127);
    }
    os_close(exec_pipe[1]);
    char launch_error[16];
    i64 launch_bytes = os_read_handle(exec_pipe[0], launch_error, sizeof(launch_error));
    os_close(exec_pipe[0]);
    if (launch_bytes > 0) {
        process_append(&g_process_stderr, launch_error, launch_bytes);
        os_close(output_pipe[0]); os_close(output_pipe[1]);
        i32 launch_status = 0;
        os_process_wait(child, &launch_status, 0);
        return -1;
    }
    os_close(output_pipe[1]);
    g_process_started = 1;
    struct process_pollfd pipe;
    pipe.descriptor = output_pipe[0]; pipe.events = 1; pipe.returned = 0;
    i64 started_at = os_millis();
    i32 status = 0, child_done = 0, marker_seen = 0, stopped = 0;
    char buffer[4096];
    for (;;) {
        i64 remaining = timeout_ms - (os_millis() - started_at);
        i64 poll_ms = remaining < 50 ? (remaining > 0 ? remaining : 0) : 50;
        i64 ready = os_syscall3(MUTYX_SYS_POLL, (i64)&pipe, 1, poll_ms);
        if (pipe.descriptor >= 0 && (pipe.returned & (1 | 8 | 16))) {
            i64 count = os_read(pipe.descriptor, buffer, sizeof(buffer));
            if (count > 0) {
                process_append(&g_process_stdout, buffer, count);
                if (marker[0] != 0 && process_contains(g_process_stdout, marker))
                    marker_seen = 1;
            } else {
                os_close(pipe.descriptor);
                pipe.descriptor = -1;
            }
            pipe.returned = 0;
        }
        if (!child_done && os_process_wait(child, &status, 1) == child)
            child_done = 1;
        if (marker_seen || (!marker_seen && os_millis() - started_at >= timeout_ms)) {
            if (!child_done) {
                os_syscall3(MUTYX_SYS_KILL, child, 9, 0);
                os_process_wait(child, &status, 0);
                child_done = 1;
                stopped = 1;
            } else if (!marker_seen) {
                stopped = 1;
            }
        }
        if (child_done && pipe.descriptor < 0) {
            if (marker[0] == 0) marker_seen = 1;
            break;
        }
        if (stopped) break;
        if (ready < 0 && pipe.descriptor < 0) break;
    }
    if (pipe.descriptor >= 0) os_close(pipe.descriptor);
    return marker_seen ? 0 : -1;
}
#endif

i64 mutyx_system_run(const void *handle) {
    const mutyx_list *arguments = (const mutyx_list *)handle;
    g_process_stdout = "";
    g_process_stderr = "";
    g_process_started = 0;
#if defined(_WIN32)
    return process_run_windows(arguments);
#else
    return process_run_posix(arguments);
#endif
}

i64 mutyx_system_run_until(const void *handle, const char *marker,
                            i64 timeout_ms) {
    const mutyx_list *arguments = (const mutyx_list *)handle;
    if (arguments == MUTYX_NULL || arguments->length <= 0 || arguments->kind != 2)
        rt_fail("MutyX runtime error MTX4011: system.run_until expects a non-empty command.");
    if (timeout_ms < 0)
        rt_fail("MutyX runtime error MTX4011: system.run_until timeout must be non-negative.");
    g_process_stdout = "";
    g_process_stderr = "";
    g_process_started = 0;
#if defined(_WIN32)
    return process_run_until_windows(arguments, marker, timeout_ms);
#else
    return process_run_until_posix(arguments, marker, timeout_ms);
#endif
}

char *mutyx_process_stdout(void) {
    return text_copy(g_process_stdout, s_len(g_process_stdout));
}

char *mutyx_process_stderr(void) {
    return text_copy(g_process_stderr, s_len(g_process_stderr));
}

i32 mutyx_process_started(void) { return g_process_started; }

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

char *mutyx_text_from_codes_utf8(const void *handle) {
    const mutyx_list *list = (const mutyx_list *)handle;
    u64 byte_count = 0;
    for (i64 index = 0; index < list->length; index++) {
        i64 code = list->items[index];
        if (code < 0 || code > 0x10FFFF ||
            (code >= 0xD800 && code <= 0xDFFF)) {
            rt_fail("MutyX runtime error MTX4011: invalid Unicode scalar value");
        }
        byte_count += code == 0 ? 2 : code < 0x80 ? 1 : code < 0x800 ? 2 : code < 0x10000 ? 3 : 4;
    }
    char *result = (char *)mutyx_alloc(byte_count + 1);
    u64 at = 0;
    for (i64 index = 0; index < list->length; index++) {
        u32 code = (u32)list->items[index];
        at += utf8_encode(code, result + at);
    }
    result[at] = 0;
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
    u64 bytes = s_len(text);
    for (u64 at = 0; at < bytes;) {
        u32 code = utf8_code(text, at);
        u64 width = utf8_width(text, at);
        if (code == 0) length += 4;
        else if (code == '\\' || code == '"' || code == '\n') length += 2;
        else length += width;
        at += width;
    }
    return length;
}

static u64 text_escape(const char *text, char *out) {
    u64 position = 0;
    out[position++] = '"';
    u64 bytes = s_len(text);
    for (u64 at = 0; at < bytes;) {
        u32 code = utf8_code(text, at);
        u64 width = utf8_width(text, at);
        if (code == 0) {
            out[position++] = '\\'; out[position++] = 'x';
            out[position++] = '0'; out[position++] = '0';
        } else if (code == '\\') {
            out[position++] = '\\'; out[position++] = '\\';
        } else if (code == '"') {
            out[position++] = '\\'; out[position++] = '"';
        } else if (code == '\n') {
            out[position++] = '\\'; out[position++] = 'n';
        } else {
            for (u64 byte = 0; byte < width; byte++) out[position++] = text[at + byte];
        }
        at += width;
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
    char *result = (char *)mutyx_alloc(total * 2 + 1);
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

char *mutyx_text_quote(const char *text) {
    u64 length = text_escaped_length(text);
    char *result = (char *)mutyx_alloc(length + 1);
    u64 written = text_escape(text, result);
    result[written] = 0;
    return result;
}

typedef char *(*mutyx_struct_formatter)(const void *);

char *mutyx_list_struct_to_text(const void *handle, const void *formatter) {
    const mutyx_list *list = (const mutyx_list *)handle;
    mutyx_struct_formatter render = (mutyx_struct_formatter)formatter;
    char *result = (char *)mutyx_alloc(2);
    result[0] = '[';
    result[1] = 0;
    for (i64 index = 0; index < list->length; index++) {
        if (index > 0) result = mutyx_text_concat(result, ", ");
        result = mutyx_text_concat(
            result, render((const void *)(u64)list->items[index])
        );
    }
    return mutyx_text_concat(result, "]");
}

/* ------------------------------------------------------------------ */
/* Files                                                               */
/* ------------------------------------------------------------------ */
/* Read in chunks and grow by doubling: no size query syscall is needed, so
   the same code works on every target.  The 8 MiB limit matches managed
   mode's filesystem.read_bytes. */
#define MUTYX_FILE_LIMIT (@READ_BYTES_LIMIT@u)

i32 mutyx_file_exists(const char *path) { return os_file_exists(path); }

i32 mutyx_is_directory(const char *path) { return os_is_directory(path); }

i64 mutyx_file_size(const char *path) { return os_file_size(path); }

void mutyx_remove_file(const char *path) { (void)os_remove_file(path); }

char *mutyx_basename(const char *path) {
    u64 length = s_len(path);
    u64 start = 0;
    for (u64 index = 0; index < length; index++) {
        if (path[index] == '/') start = index + 1;
#if defined(_WIN32)
        else if (path[index] == '\\') start = index + 1;
#endif
    }
    return text_copy(path + start, length - start);
}

char *mutyx_path_join(const char *left, const char *right) {
    u64 left_length = s_len(left);
    u64 right_length = s_len(right);
#if defined(_WIN32)
    i32 right_has_drive = right_length >= 2 &&
        (((right[0] >= 'A' && right[0] <= 'Z') ||
          (right[0] >= 'a' && right[0] <= 'z')) && right[1] == ':');
    i32 right_absolute = right[0] == '/' || right[0] == '\\' || right_has_drive;
    if (right_absolute) {
        if ((right[0] == '/' || right[0] == '\\') &&
            !right_has_drive &&
            left_length >= 2 && left[1] == ':') {
            char *result = (char *)mutyx_alloc(left_length + right_length + 2);
            result[0] = left[0];
            result[1] = ':';
            for (u64 index = 0; index < right_length; index++) {
                result[index + 2] = right[index];
            }
            result[right_length + 2] = 0;
            return result;
        }
        return text_copy(right, right_length);
    }
    i32 separated = left_length > 0 &&
        (left[left_length - 1] == '/' || left[left_length - 1] == '\\');
    u64 extra = left_length > 0 && !separated ? 1 : 0;
    char *result = (char *)mutyx_alloc(left_length + extra + right_length + 1);
    for (u64 index = 0; index < left_length; index++) result[index] = left[index];
    u64 at = left_length;
    if (extra) result[at++] = '\\';
    for (u64 index = 0; index < right_length; index++) result[at++] = right[index];
    result[at] = 0;
    return result;
#else
    if (right_length > 0 && right[0] == '/') return text_copy(right, right_length);
    i32 separated = left_length > 0 && left[left_length - 1] == '/';
    u64 extra = left_length > 0 && !separated ? 1 : 0;
    char *result = (char *)mutyx_alloc(left_length + extra + right_length + 1);
    for (u64 index = 0; index < left_length; index++) result[index] = left[index];
    u64 at = left_length;
    if (extra) result[at++] = '/';
    for (u64 index = 0; index < right_length; index++) result[at++] = right[index];
    result[at] = 0;
    return result;
#endif
}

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

char *mutyx_read_text(const char *path) {
    i64 handle = os_open(path);
    if (handle < 0) {
        rt_fail_path("MutyX runtime error MTX4006: Cannot open file: ", path);
    }
    u64 capacity = 65536;
    u64 total = 0;
    char *buffer = (char *)mutyx_alloc(capacity);
    for (;;) {
        if (total == capacity) {
            u64 next_capacity = capacity * 2;
            char *grown = (char *)mutyx_alloc(next_capacity);
            for (u64 index = 0; index < total; index++) grown[index] = buffer[index];
            buffer = grown;
            capacity = next_capacity;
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
    char *result = (char *)mutyx_alloc(total * 2 + 1);
    u64 source = 0;
    u64 target = 0;
    while (source < total) {
        char value = buffer[source++];
        if (value == '\r') {
            if (source < total && buffer[source] == '\n') source++;
            result[target++] = '\n';
        } else if (value == 0) {
            result[target++] = (char)0xC0;
            result[target++] = (char)0x80;
        } else {
            result[target++] = value;
        }
    }
    result[target] = 0;
    return result;
}

void mutyx_write_text_file(const char *path, const char *text) {
    i64 handle = os_create(path);
    if (handle < 0) {
        rt_fail_path("MutyX runtime error MTX4006: Cannot write file: ", path);
    }
    u64 bytes = s_len(text), start = 0;
    for (u64 at = 0; at < bytes;) {
        if ((u8)text[at] == 0xC0u && at + 1 < bytes &&
            (u8)text[at + 1] == 0x80u) {
            if (at > start && os_write_handle(handle, text + start, (i64)(at - start)) < 0) {
                os_close(handle);
                rt_fail_path("MutyX runtime error MTX4006: Cannot write file: ", path);
            }
            u8 zero = 0;
            if (os_write_handle(handle, (const char *)&zero, 1) < 0) {
                os_close(handle);
                rt_fail_path("MutyX runtime error MTX4006: Cannot write file: ", path);
            }
            at += 2;
            start = at;
        } else {
            at += utf8_width(text, at);
        }
    }
    if (bytes > start && os_write_handle(handle, text + start, (i64)(bytes - start)) < 0) {
        os_close(handle);
        rt_fail_path("MutyX runtime error MTX4006: Cannot write file: ", path);
    }
    os_close(handle);
}

void mutyx_write_bytes(const char *path, const void *values) {
    const mutyx_list *list = (const mutyx_list *)values;
    for (i64 index = 0; index < list->length; index++) {
        i64 value = list->items[index];
        if (value < 0 || value > 255) {
            rt_fail("MutyX runtime error MTX4011: filesystem.write_bytes needs byte values in 0..255");
        }
    }
    u8 *payload = (u8 *)mutyx_alloc((u64)list->length + 1);
    for (i64 index = 0; index < list->length; index++) {
        payload[index] = (u8)list->items[index];
    }
    i64 handle = os_create(path);
    if (handle < 0) {
        rt_fail_path("MutyX runtime error MTX4006: Cannot write file: ", path);
    }
    if (os_write_handle(handle, (const char *)payload, (u64)list->length) < 0) {
        os_close(handle);
        rt_fail_path("MutyX runtime error MTX4006: Cannot write file: ", path);
    }
    os_close(handle);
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
#define MUTYX_GUI_WHEEL_UP 0x2002u
#define MUTYX_GUI_WHEEL_DOWN 0x2003u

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
    if (code == MUTYX_GUI_WHEEL_UP) return text_copy("wheelup", 7);
    if (code == MUTYX_GUI_WHEEL_DOWN) return text_copy("wheeldown", 9);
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

typedef struct {
    unsigned short size;
    unsigned short version;
    u32 flags;
    unsigned char pixel_type;
    unsigned char colour_bits;
    unsigned char red_bits, red_shift;
    unsigned char green_bits, green_shift;
    unsigned char blue_bits, blue_shift;
    unsigned char alpha_bits, alpha_shift;
    unsigned char accum_bits, accum_red, accum_green, accum_blue, accum_alpha;
    unsigned char depth_bits, stencil_bits, aux_buffers, layer_type, reserved;
    u32 layer_mask, visible_mask, damage_mask;
} gui_pixel_format;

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
__declspec(dllimport) i32 __stdcall ChoosePixelFormat(
    void *dc, const gui_pixel_format *format);
__declspec(dllimport) i32 __stdcall SetPixelFormat(
    void *dc, i32 format, const gui_pixel_format *descriptor);
__declspec(dllimport) i32 __stdcall SwapBuffers(void *dc);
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
__declspec(dllimport) void *__stdcall SetCapture(void *window);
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

/* System OpenGL 1.1 / WGL imports. */
__declspec(dllimport) void *__stdcall wglCreateContext(void *dc);
__declspec(dllimport) i32 __stdcall wglMakeCurrent(void *dc, void *context);
__declspec(dllimport) i32 __stdcall wglDeleteContext(void *context);
__declspec(dllimport) i32 __stdcall wglUseFontBitmapsA(void *dc, u32 first,
                                                       u32 count, u32 base);
__declspec(dllimport) void __stdcall glEnable(u32 capability);
__declspec(dllimport) void __stdcall glDisable(u32 capability);
__declspec(dllimport) void __stdcall glDepthFunc(u32 function);
__declspec(dllimport) void __stdcall glCullFace(u32 face);
__declspec(dllimport) void __stdcall glClearColor(float red, float green,
                                                  float blue, float alpha);
__declspec(dllimport) void __stdcall glClear(u32 mask);
__declspec(dllimport) void __stdcall glViewport(i32 x, i32 y, i32 width,
                                                 i32 height);
__declspec(dllimport) void __stdcall glMatrixMode(u32 mode);
__declspec(dllimport) void __stdcall glLoadIdentity(void);
__declspec(dllimport) void __stdcall glFrustum(double left, double right,
    double bottom, double top, double near_value, double far_value);
__declspec(dllimport) void __stdcall glTranslatef(float x, float y, float z);
__declspec(dllimport) void __stdcall glRotatef(float angle, float x, float y,
                                               float z);
__declspec(dllimport) void __stdcall glBegin(u32 mode);
__declspec(dllimport) void __stdcall glEnd(void);
__declspec(dllimport) void __stdcall glColor3ub(unsigned char red,
    unsigned char green, unsigned char blue);
__declspec(dllimport) void __stdcall glNormal3f(float x, float y, float z);
__declspec(dllimport) void __stdcall glVertex3f(float x, float y, float z);
__declspec(dllimport) void __stdcall glColorMaterial(u32 face, u32 mode);
__declspec(dllimport) void __stdcall glMaterialfv(u32 face, u32 parameter,
                                                   const float *values);
__declspec(dllimport) void __stdcall glShadeModel(u32 mode);
__declspec(dllimport) void __stdcall glLightfv(u32 light, u32 parameter,
                                               const float *values);
__declspec(dllimport) void __stdcall glLightModelfv(u32 parameter,
                                                    const float *values);
__declspec(dllimport) u32 __stdcall glGenLists(i32 range);
__declspec(dllimport) void __stdcall glNewList(u32 list, u32 mode);
__declspec(dllimport) void __stdcall glEndList(void);
__declspec(dllimport) void __stdcall glCallList(u32 list);
__declspec(dllimport) void __stdcall glDeleteLists(u32 list, i32 range);
__declspec(dllimport) void __stdcall glFlush(void);
__declspec(dllimport) void __stdcall glPushMatrix(void);
__declspec(dllimport) void __stdcall glPopMatrix(void);
__declspec(dllimport) void __stdcall glOrtho(double left, double right,
    double bottom, double top, double near_value, double far_value);
__declspec(dllimport) void __stdcall glVertex2f(float x, float y);
__declspec(dllimport) void __stdcall glRasterPos2f(float x, float y);
__declspec(dllimport) void __stdcall glListBase(u32 base);
__declspec(dllimport) void __stdcall glCallLists(i32 count, u32 type,
                                                 const void *lists);
__declspec(dllimport) void __stdcall glFogi(u32 parameter, i32 value);
__declspec(dllimport) void __stdcall glFogf(u32 parameter, float value);
__declspec(dllimport) void __stdcall glFogfv(u32 parameter,
                                             const float *values);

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
static void *gui_gl_dc = MUTYX_NULL;
static void *gui_gl_context = MUTYX_NULL;
static u32 gui_gl_model = 0;
static u32 gui_gl_font = 0;
static i32 gui_gl_building = 0;
static i32 gui_gl_mode = 0;
static i32 gui_gl_active = 0;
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
        if (dc != MUTYX_NULL && !gui_gl_active && gui_memory != MUTYX_NULL) {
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
        SetCapture(window);
        gui_push_event(MUTYX_GUI_CLICK);
        return 0;
    case 0x0202u: /* WM_LBUTTONUP */
        gui_mouse_x = (i32)(short)(l_param & 0xFFFF);
        gui_mouse_y = (i32)(short)((l_param >> 16) & 0xFFFF);
        ReleaseCapture();
        gui_push_event(MUTYX_GUI_RELEASE);
        return 0;
    case 0x020Au: /* WM_MOUSEWHEEL */
        gui_push_event((short)((w_param >> 16) & 0xFFFFu) > 0
                       ? MUTYX_GUI_WHEEL_UP : MUTYX_GUI_WHEEL_DOWN);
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

/* --- MutyX's native OpenGL 1.1 scene surface ----------------------- */
#define G3D_COLOR 0x4000u
#define G3D_DEPTH 0x0100u
#define G3D_DEPTH_TEST 0x0B71u
#define G3D_LEQUAL 0x0203u
#define G3D_CULL 0x0B44u
#define G3D_BACK 0x0405u
#define G3D_LIGHTING 0x0B50u
#define G3D_LIGHT0 0x4000u
#define G3D_COLOR_MATERIAL 0x0B57u
#define G3D_FRONT_AND_BACK 0x0408u
#define G3D_EMISSION 0x1600u
#define G3D_AMBIENT_DIFFUSE 0x1602u
#define G3D_NORMALIZE 0x0BA1u
#define G3D_PROJECTION 0x1701u
#define G3D_MODELVIEW 0x1700u
#define G3D_QUADS 0x0007u
#define G3D_COMPILE 0x1300u
#define G3D_SMOOTH 0x1D01u
#define G3D_LIGHT_MODEL_AMBIENT 0x0B53u
#define G3D_POSITION 0x1203u
#define G3D_DIFFUSE 0x1201u
#define G3D_FOG 0x0B60u
#define G3D_FOG_MODE 0x0B65u
#define G3D_FOG_DENSITY 0x0B62u
#define G3D_FOG_COLOR 0x0B66u
#define G3D_EXP2 0x0801u
#define G3D_UNSIGNED_BYTE 0x1401u

static void gui_gl_close(void) {
    if (gui_gl_context != MUTYX_NULL) {
        wglMakeCurrent(MUTYX_NULL, MUTYX_NULL);
        wglDeleteContext(gui_gl_context);
        gui_gl_context = MUTYX_NULL;
    }
    if (gui_gl_dc != MUTYX_NULL && gui_window != MUTYX_NULL)
        ReleaseDC(gui_window, gui_gl_dc);
    gui_gl_dc = MUTYX_NULL;
    gui_gl_model = gui_gl_font = 0;
    gui_gl_building = gui_gl_active = 0;
}

void mutyx_graphics3d_open(void) {
    gui_pixel_format format;
    i32 selected;
    float ambient[4] = {0.42f, 0.42f, 0.44f, 1.0f};
    void *font, *previous;
    if (gui_gl_active || gui_recording || gui_snapshot_wanted) return;
    if (gui_window == MUTYX_NULL)
        rt_fail("MutyX runtime error MTX4006: graphics3d.open needs an open window");
    gui_gl_dc = GetDC(gui_window);
    if (gui_gl_dc == MUTYX_NULL)
        rt_fail("MutyX runtime error MTX4006: OpenGL could not acquire the window");
    for (u32 index = 0; index < sizeof format; index++)
        ((u8 *)&format)[index] = 0;
    format.size = (unsigned short)sizeof format;
    format.version = 1;
    /* Single-buffered compatibility surface avoids a driver-side blocking
       swap on the system's legacy OpenGL 1.1 implementation. */
    format.flags = 0x00000004u | 0x00000020u;
    format.pixel_type = 0;
    format.colour_bits = 32;
    format.alpha_bits = 8;
    format.depth_bits = 24;
    selected = ChoosePixelFormat(gui_gl_dc, &format);
    if (selected == 0 || !SetPixelFormat(gui_gl_dc, selected, &format)) {
        gui_gl_close();
        rt_fail("MutyX runtime error MTX4006: OpenGL could not set the window pixel format");
    }
    gui_gl_context = wglCreateContext(gui_gl_dc);
    if (gui_gl_context == MUTYX_NULL || !wglMakeCurrent(gui_gl_dc, gui_gl_context)) {
        gui_gl_close();
        rt_fail("MutyX runtime error MTX4006: OpenGL could not create a context");
    }
    gui_gl_active = 1;
    glEnable(G3D_DEPTH_TEST); glDepthFunc(G3D_LEQUAL);
    glEnable(G3D_CULL); glCullFace(G3D_BACK);
    glEnable(G3D_LIGHTING); glEnable(G3D_LIGHT0);
    glEnable(G3D_COLOR_MATERIAL);
    glColorMaterial(G3D_FRONT_AND_BACK, G3D_AMBIENT_DIFFUSE);
    glEnable(G3D_NORMALIZE); glShadeModel(G3D_SMOOTH);
    glLightModelfv(G3D_LIGHT_MODEL_AMBIENT, ambient);
    gui_gl_font = glGenLists(128);
    font = CreateFontA(-14, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI");
    previous = font != MUTYX_NULL ? SelectObject(gui_gl_dc, font) : MUTYX_NULL;
    if (gui_gl_font && font != MUTYX_NULL)
        wglUseFontBitmapsA(gui_gl_dc, 0, 128, gui_gl_font);
    if (previous != MUTYX_NULL) SelectObject(gui_gl_dc, previous);
    if (font != MUTYX_NULL) DeleteObject(font);
}

void mutyx_graphics3d_begin_model(void) {
    if (!gui_gl_active) return;
    if (gui_gl_model) glDeleteLists(gui_gl_model, 1);
    gui_gl_model = glGenLists(1);
    if (!gui_gl_model)
        rt_fail("MutyX runtime error MTX4006: OpenGL could not allocate model geometry");
    glNewList(gui_gl_model, G3D_COMPILE);
    gui_gl_building = 1;
}

static void gui_gl_face(float nx, float ny, float nz,
                        float ax, float ay, float az, float bx, float by,
                        float bz, float cx, float cy, float cz, float dx,
                        float dy, float dz) {
    glNormal3f(nx, ny, nz);
    glVertex3f(ax, ay, az); glVertex3f(bx, by, bz);
    glVertex3f(cx, cy, cz); glVertex3f(dx, dy, dz);
}

void mutyx_graphics3d_cube(i64 x, i64 y, i64 z, i64 size, i64 colour) {
    float h, fx, fy, fz, emission[4] = {1.35f, 0.76f, 0.18f, 1.0f};
    float dark[4] = {0.0f, 0.0f, 0.0f, 1.0f};
    u32 c = (u32)colour;
    if (!gui_gl_active || size <= 0) return;
    h = (float)size * 0.5f; fx = (float)x; fy = (float)y; fz = (float)z;
    if (!gui_gl_building && gui_gl_mode == 2 &&
        ((c >> 16) & 255u) >= 180u && ((c >> 8) & 255u) >= 90u &&
        (c & 255u) <= 155u)
        glMaterialfv(G3D_FRONT_AND_BACK, G3D_EMISSION, emission);
    glColor3ub((unsigned char)((c >> 16) & 255u),
               (unsigned char)((c >> 8) & 255u), (unsigned char)(c & 255u));
    glBegin(G3D_QUADS);
    gui_gl_face(0,0,1,fx-h,fy-h,fz+h,fx+h,fy-h,fz+h,fx+h,fy+h,fz+h,fx-h,fy+h,fz+h);
    gui_gl_face(0,0,-1,fx+h,fy-h,fz-h,fx-h,fy-h,fz-h,fx-h,fy+h,fz-h,fx+h,fy+h,fz-h);
    gui_gl_face(1,0,0,fx+h,fy-h,fz+h,fx+h,fy-h,fz-h,fx+h,fy+h,fz-h,fx+h,fy+h,fz+h);
    gui_gl_face(-1,0,0,fx-h,fy-h,fz-h,fx-h,fy-h,fz+h,fx-h,fy+h,fz+h,fx-h,fy+h,fz-h);
    gui_gl_face(0,1,0,fx-h,fy+h,fz+h,fx+h,fy+h,fz+h,fx+h,fy+h,fz-h,fx-h,fy+h,fz-h);
    gui_gl_face(0,-1,0,fx-h,fy-h,fz-h,fx+h,fy-h,fz-h,fx+h,fy-h,fz+h,fx-h,fy-h,fz+h);
    glEnd();
    glMaterialfv(G3D_FRONT_AND_BACK, G3D_EMISSION, dark);
}

void mutyx_graphics3d_end_model(void) {
    if (gui_gl_active && gui_gl_building) glEndList();
    gui_gl_building = 0;
}

void mutyx_graphics3d_begin_frame(i64 mode) {
    float r, g, b, direction[4], diffuse[4], fog[4];
    if (!gui_gl_active) return;
    if (mode < 0) mode = 0; if (mode > 2) mode = 2;
    if (mode == 0) { r=0.53f; g=0.73f; b=0.86f; }
    else if (mode == 2) { r=0.035f; g=0.055f; b=0.12f; }
    else { r=0.80f; g=0.48f; b=0.34f; }
    gui_gl_mode = (i32)mode;
    glClearColor(r,g,b,1.0f); glClear(G3D_COLOR | G3D_DEPTH);
    glViewport(0,0,gui_pixel_width,gui_pixel_height);
    glMatrixMode(G3D_PROJECTION); glLoadIdentity();
    {
        double top=0.41421356237;
        double aspect=(double)gui_pixel_width/(double)(gui_pixel_height>0?gui_pixel_height:1);
        glFrustum(-top*aspect,top*aspect,-top,top,1.0,250.0);
    }
    glMatrixMode(G3D_MODELVIEW); glLoadIdentity();
    direction[0]=mode==2?0.25f:-0.45f; direction[1]=0.85f;
    direction[2]=mode==2?-0.40f:0.35f; direction[3]=0.0f;
    diffuse[0]=mode==2?0.50f:1.0f; diffuse[1]=mode==2?0.62f:0.91f;
    diffuse[2]=1.0f; diffuse[3]=1.0f;
    glLightfv(G3D_LIGHT0,G3D_POSITION,direction);
    glLightfv(G3D_LIGHT0,G3D_DIFFUSE,diffuse);
    fog[0]=r; fog[1]=g; fog[2]=b; fog[3]=1.0f;
    glFogi(G3D_FOG_MODE,(i32)G3D_EXP2);
    glFogf(G3D_FOG_DENSITY,mode==2?0.012f:0.009f);
    glFogfv(G3D_FOG_COLOR,fog); glEnable(G3D_FOG);
}

void mutyx_graphics3d_camera(i64 tx,i64 ty,i64 tz,i64 yaw,i64 pitch,i64 distance) {
    if (!gui_gl_active) return;
    glMatrixMode(G3D_MODELVIEW); glLoadIdentity();
    glTranslatef(0.0f,0.0f,(float)-distance);
    glRotatef((float)pitch,1.0f,0.0f,0.0f);
    glRotatef((float)yaw,0.0f,1.0f,0.0f);
    glTranslatef((float)-tx,(float)-ty,(float)-tz);
}
void mutyx_graphics3d_draw_model(void) {
    if (gui_gl_active && gui_gl_model) glCallList(gui_gl_model);
}
static void gui_gl_hud_begin(void) {
    glDisable(G3D_LIGHTING); glDisable(G3D_DEPTH_TEST); glDisable(G3D_CULL);
    glMatrixMode(G3D_PROJECTION); glPushMatrix(); glLoadIdentity();
    glOrtho(0,gui_width,gui_height,0,-1,1);
    glMatrixMode(G3D_MODELVIEW); glPushMatrix(); glLoadIdentity();
}
static void gui_gl_hud_end(void) {
    glPopMatrix(); glMatrixMode(G3D_PROJECTION); glPopMatrix();
    glMatrixMode(G3D_MODELVIEW);
    glEnable(G3D_DEPTH_TEST); glEnable(G3D_LIGHTING); glEnable(G3D_CULL);
}
void mutyx_graphics3d_hud_box(i64 x,i64 y,i64 width,i64 height,i64 colour) {
    u32 c=(u32)colour;
    if (!gui_gl_active || width<=0 || height<=0) return;
    gui_gl_hud_begin();
    glColor3ub((unsigned char)((c>>16)&255u),(unsigned char)((c>>8)&255u),(unsigned char)(c&255u));
    glBegin(G3D_QUADS); glVertex2f((float)x,(float)y);
    glVertex2f((float)(x+width),(float)y); glVertex2f((float)(x+width),(float)(y+height));
    glVertex2f((float)x,(float)(y+height)); glEnd(); gui_gl_hud_end();
}
void mutyx_graphics3d_hud_text(const char *text,i64 x,i64 y,i64 colour) {
    u32 c=(u32)colour; i32 length=0;
    if (!gui_gl_active || !gui_gl_font || text==MUTYX_NULL) return;
    while (text[length] && length<240) length++;
    gui_gl_hud_begin();
    glColor3ub((unsigned char)((c>>16)&255u),(unsigned char)((c>>8)&255u),(unsigned char)(c&255u));
    glRasterPos2f((float)x,(float)y); glListBase(gui_gl_font);
    glCallLists(length,G3D_UNSIGNED_BYTE,text); gui_gl_hud_end();
}
void mutyx_graphics3d_present(void) {
    if (!gui_gl_active) return;
    /* OpenGL replaces window.present's GDI blit, but it must still service
       the Win32 queue or the window appears hung and mouse input is lost. */
    gui_pump();
    glFlush();
}

#else /* the ELF targets have no window layer */

static void gui_create_window(const char *title) {
    (void)title;
    rt_fail("MutyX runtime error MTX4006: window.open is not available on "
            "this target (managed mode and Windows natives only)");
}

static void gui_gl_close(void) {}
void mutyx_graphics3d_open(void) { rt_fail("MutyX runtime error MTX4006: graphics3d requires the Windows OpenGL runtime"); }
void mutyx_graphics3d_begin_model(void) {}
void mutyx_graphics3d_end_model(void) {}
void mutyx_graphics3d_cube(i64 x,i64 y,i64 z,i64 size,i64 colour) { (void)x;(void)y;(void)z;(void)size;(void)colour; }
void mutyx_graphics3d_begin_frame(i64 mode) { (void)mode; }
void mutyx_graphics3d_camera(i64 a,i64 b,i64 c,i64 d,i64 e,i64 f) { (void)a;(void)b;(void)c;(void)d;(void)e;(void)f; }
void mutyx_graphics3d_draw_model(void) {}
void mutyx_graphics3d_hud_box(i64 a,i64 b,i64 c,i64 d,i64 e) { (void)a;(void)b;(void)c;(void)d;(void)e; }
void mutyx_graphics3d_hud_text(const char *s,i64 x,i64 y,i64 c) { (void)s;(void)x;(void)y;(void)c; }
void mutyx_graphics3d_present(void) {}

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
    gui_gl_close();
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
__attribute__((noreturn)) void mutyx_start(i64 *initial_stack) {
    process_argc = initial_stack[0];
    process_argv = (char **)&initial_stack[1];
    process_envp = (char **)&initial_stack[2 + process_argc];
    mutyx_main();
    os_exit(0);
}
__asm__(".globl _start\n"
        "_start:\n"
        "mov %rsp, %rdi\n"
        "call mutyx_start\n"
        "ud2\n");
#endif
"""

RUNTIME_SOURCE = (
    _SOURCE.replace("@ARENA_BYTES@", str(ARENA_BYTES)).replace(
        "@READ_BYTES_LIMIT@", str(READ_BYTES_LIMIT)
    )
)
