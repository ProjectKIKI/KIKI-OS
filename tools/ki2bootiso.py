#!/usr/bin/env python3
"""Create a bootable KIKI VM smoke or stage-1 installer ISO image.

This is intentionally an early boot/install milestone. The ISO boots the
KIKI-built kernel with a generated initramfs. Smoke mode proves the bootloader,
kernel, and init handoff. Installer mode adds a console TUI that mounts the
installer media, lets the operator select an initial package set from the
bundled ki2 repository, partitions a VM disk, formats ESP/root filesystems,
extracts selected packages, and installs UEFI fallback boot files after
explicit confirmation. A legacy stage-1 image writer remains available as a
rescue path.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import re
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from typing import Any


UTC = dt.timezone.utc
DEFAULT_STAGE1_RELEASE = "stage1-v1"

INIT_C = r"""
typedef unsigned long size_t;
typedef long ssize_t;
typedef unsigned long long u64;

#define NULL ((void *)0)
#define STDIN_FILENO 0
#define STDOUT_FILENO 1
#define STDERR_FILENO 2

#define O_RDONLY 0
#define O_WRONLY 1
#define O_RDWR 2
#define O_CREAT 0100
#define O_APPEND 02000
#define O_TRUNC 01000
#define O_NOCTTY 0400
#define O_NONBLOCK 04000
#define O_DIRECTORY 0200000

#define MS_RDONLY 1
#define MS_MOVE 8192
#define MS_REC 16384
#define MS_PRIVATE (1UL << 18)
#define EBUSY 16
#define EINTR 4
#define EIO 5
#define ENOTTY 25

#define SYS_read 0
#define SYS_write 1
#define SYS_open 2
#define SYS_close 3
#define SYS_ioctl 16
#define SYS_pipe 22
#define SYS_select 23
#define SYS_nanosleep 35
#define SYS_dup2 33
#define SYS_dup 32
#define SYS_pause 34
#define SYS_fork 57
#define SYS_execve 59
#define SYS_wait4 61
#define SYS_fsync 74
#define SYS_chdir 80
#define SYS_rename 82
#define SYS_mkdir 83
#define SYS_unlink 87
#define SYS_symlink 88
#define SYS_readlink 89
#define SYS_chmod 90
#define SYS_chown 92
#define SYS_setsid 112
#define SYS_chroot 161
#define SYS_sync 162
#define SYS_mount 165
#define SYS_umount2 166
#define SYS_reboot 169
#define SYS_getdents64 217
#define SYS_exit 60

#define WNOHANG 1

#define GUI_INSTALL_REQUEST_PATH "/run/kiki/gui-install.request"
#define GUI_INSTALL_PROGRESS_PATH "/run/kiki/install-progress.state"
#define GUI_INSTALL_PROGRESS_TMP_PATH "/run/kiki/install-progress.state.tmp"
#define GUI_REBOOT_REQUEST_PATH "/run/kiki/gui-reboot.request"
#define NETINSTALL_CONFIG "/etc/kiki/netinstall.json"
#define NETINSTALL_MEDIA "/run/kiki/netinstall-media"
#define NETINSTALL_KEY "/etc/ki2/trust/netinstall-repo.ed25519.pub"
#define NETINSTALL_URL "https://repo.kikios.kr/ki2/v1.3/stable/"
static int cli_netinstall = 0;

#define BLKRRPART 0x125f
#define KIKI_TCGETS 0x5401
#define KIKI_TCSETS 0x5402
#define KIKI_ECHO 0000010
#define KIKI_ECHONL 0000100

/* Linux x86-64 kernel termios layout for the TCGETS/TCSETS ioctls. */
struct kiki_termios {
    unsigned int input_flags;
    unsigned int output_flags;
    unsigned int control_flags;
    unsigned int local_flags;
    unsigned char line;
    unsigned char control_chars[19];
};

_Static_assert(sizeof(struct kiki_termios) == 36, "unexpected kernel termios layout");

#define LINUX_REBOOT_MAGIC1 0xfee1dead
#define LINUX_REBOOT_MAGIC2 672274793
#define LINUX_REBOOT_CMD_RESTART 0x01234567
#define LINUX_REBOOT_CMD_POWER_OFF 0x4321fedc

struct ktimespec {
    long tv_sec;
    long tv_nsec;
};

struct linux_dirent64 {
    u64 d_ino;
    long long d_off;
    unsigned short d_reclen;
    unsigned char d_type;
    char d_name[];
};

static long ksys(long n, long a, long b, long c, long d, long e, long f) {
    register long r10 __asm__("r10") = d;
    register long r8 __asm__("r8") = e;
    register long r9 __asm__("r9") = f;
    long ret;
    __asm__ volatile(
        "syscall"
        : "=a"(ret)
        : "a"(n), "D"(a), "S"(b), "d"(c), "r"(r10), "r"(r8), "r"(r9)
        : "rcx", "r11", "memory");
    return ret;
}

static char copy_buffer[1024 * 1024];
static char preferred_install_disk[128];
static int gui_install_active = 0;
static int gui_install_succeeded = 0;
static int gui_failure_reported = 0;
static int gui_install_last_percent = 0;
static int gui_packages_installed = 0;
static int gui_packages_total = 0;
static char gui_current_package[64];

static size_t kstrlen(const char *text) {
    size_t len = 0;
    while (text && text[len]) {
        len++;
    }
    return len;
}

static int kstrcmp(const char *a, const char *b) {
    while (*a && *a == *b) {
        a++;
        b++;
    }
    return (unsigned char)*a - (unsigned char)*b;
}

static int starts_with(const char *value, const char *prefix) {
    while (*prefix) {
        if (*value++ != *prefix++) {
            return 0;
        }
    }
    return 1;
}

static int ends_with(const char *value, const char *suffix) {
    size_t value_len = kstrlen(value);
    size_t suffix_len = kstrlen(suffix);
    if (suffix_len > value_len) {
        return 0;
    }
    return kstrcmp(value + value_len - suffix_len, suffix) == 0;
}

static int contains(const char *value, const char *needle) {
    if (!*needle) {
        return 1;
    }
    for (; *value; value++) {
        const char *a = value;
        const char *b = needle;
        while (*a && *b && *a == *b) {
            a++;
            b++;
        }
        if (!*b) {
            return 1;
        }
    }
    return 0;
}

static void copy_string(char *out, size_t out_size, const char *value) {
    size_t i = 0;
    if (out_size == 0) {
        return;
    }
    while (value[i] && i + 1 < out_size) {
        out[i] = value[i];
        i++;
    }
    out[i] = 0;
}

static size_t append_string(char *out, size_t out_size, size_t pos, const char *value) {
    while (*value && pos + 1 < out_size) {
        out[pos++] = *value++;
    }
    if (out_size) {
        out[pos < out_size ? pos : out_size - 1] = 0;
    }
    return pos;
}

static size_t append_u64(char *out, size_t out_size, size_t pos, u64 value) {
    char tmp[32];
    size_t used = 0;
    if (value == 0) {
        tmp[used++] = '0';
    } else {
        while (value && used < sizeof(tmp)) {
            tmp[used++] = (char)('0' + (value % 10));
            value /= 10;
        }
    }
    while (used && pos + 1 < out_size) {
        out[pos++] = tmp[--used];
    }
    if (out_size) {
        out[pos < out_size ? pos : out_size - 1] = 0;
    }
    return pos;
}

static size_t append_char(char *out, size_t out_size, size_t pos, char value) {
    if (pos + 1 < out_size) {
        out[pos++] = value;
    }
    if (out_size) {
        out[pos < out_size ? pos : out_size - 1] = 0;
    }
    return pos;
}

static size_t append_yaml_value(char *out, size_t out_size, size_t pos, const char *value) {
    if (!value || !value[0]) {
        return append_string(out, out_size, pos, "null");
    }
    pos = append_char(out, out_size, pos, '"');
    for (const char *p = value; *p; p++) {
        if (*p == '"' || *p == '\\') {
            pos = append_char(out, out_size, pos, '\\');
            pos = append_char(out, out_size, pos, *p);
        } else if (*p == '\n' || *p == '\r') {
            pos = append_char(out, out_size, pos, ' ');
        } else {
            pos = append_char(out, out_size, pos, *p);
        }
    }
    return append_char(out, out_size, pos, '"');
}

static u64 parse_u64(const char *value) {
    u64 result = 0;
    while (*value >= '0' && *value <= '9') {
        result = result * 10 + (u64)(*value - '0');
        value++;
    }
    return result;
}

static int write_bytes(int fd, const char *data, size_t len) {
    while (len) {
        long written = ksys(SYS_write, fd, (long)data, (long)len, 0, 0, 0);
        if (written == -EINTR) continue;
        if (written <= 0) {
            return 0;
        }
        data += written;
        len -= (size_t)written;
    }
    return 1;
}

static int write_all(int fd, const char *text) {
    return write_bytes(fd, text, kstrlen(text));
}

static int kopen(const char *path, long flags) {
    return (int)ksys(SYS_open, (long)path, flags, 0, 0, 0, 0);
}

static int kopen_mode(const char *path, long flags, long mode) {
    return (int)ksys(SYS_open, (long)path, flags, mode, 0, 0, 0);
}

static int kclose(int fd) {
    if (fd >= 0) {
        /* On Linux a failed close must not be retried: the descriptor may be reused. */
        return ksys(SYS_close, fd, 0, 0, 0, 0, 0) == 0;
    }
    return 1;
}

static int finish_written_file(int fd, int ok) {
    if (ok) {
        long result;
        do {
            result = ksys(SYS_fsync, fd, 0, 0, 0, 0, 0);
        } while (result == -EINTR);
        if (result < 0) ok = 0;
    }
    if (!kclose(fd)) ok = 0;
    return ok;
}

static void say(const char *text) {
    write_all(STDOUT_FILENO, text);
}

static void attach_console(void) {
    const char *targets[] = {"/dev/console", "/dev/tty0", "/dev/ttyS0", NULL};
    for (int i = 0; targets[i]; i++) {
        int console = kopen(targets[i], O_RDWR | O_NOCTTY);
        if (console >= 0) {
            ksys(SYS_dup2, console, STDIN_FILENO, 0, 0, 0, 0);
            ksys(SYS_dup2, console, STDOUT_FILENO, 0, 0, 0, 0);
            ksys(SYS_dup2, console, STDERR_FILENO, 0, 0, 0, 0);
            if (console > STDERR_FILENO) {
                kclose(console);
            }
            return;
        }
    }
}

static void mkdir_one(const char *path, long mode) {
    ksys(SYS_mkdir, (long)path, mode, 0, 0, 0, 0);
}

static void mkdir_p(const char *path, long mode) {
    char tmp[384];
    size_t len = 0;
    if (!path || !path[0]) {
        return;
    }
    copy_string(tmp, sizeof(tmp), path);
    while (tmp[len]) {
        len++;
    }
    for (size_t i = 1; i < len; i++) {
        if (tmp[i] == '/') {
            tmp[i] = 0;
            if (tmp[0]) {
                mkdir_one(tmp, mode);
            }
            tmp[i] = '/';
        }
    }
    mkdir_one(tmp, mode);
}

static int write_text_file(const char *path, const char *text) {
    int fd = kopen_mode(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        return 0;
    }
    return finish_written_file(fd, write_all(fd, text));
}

static int write_text_file_mode(const char *path, const char *text, long mode) {
    int fd = kopen_mode(path, O_WRONLY | O_CREAT | O_TRUNC, mode);
    if (fd < 0) {
        return 0;
    }
    int ok = write_all(fd, text);
    if (ksys(SYS_chmod, (long)path, mode, 0, 0, 0, 0) < 0) ok = 0;
    return finish_written_file(fd, ok);
}

static void remove_file(const char *path) {
    ksys(SYS_unlink, (long)path, 0, 0, 0, 0, 0);
}

static void write_gui_install_progress(const char *state, int percent, const char *phase, const char *message) {
    char content[1024];
    size_t out = 0;
    if (!gui_install_active) return;
    gui_failure_reported = state && kstrcmp(state, "failed") == 0;
    if (percent < 0) percent = 0;
    if (percent > 100) percent = 100;
    gui_install_last_percent = percent;
    out = append_string(content, sizeof(content), out, "version=1\nstate=");
    out = append_string(content, sizeof(content), out, state ? state : "running");
    out = append_string(content, sizeof(content), out, "\npercent=");
    out = append_u64(content, sizeof(content), out, (u64)percent);
    out = append_string(content, sizeof(content), out, "\nphase=");
    out = append_string(content, sizeof(content), out, phase ? phase : "");
    out = append_string(content, sizeof(content), out, "\nmessage=");
    out = append_string(content, sizeof(content), out, message ? message : "");
    out = append_string(content, sizeof(content), out, "\npackages_installed=");
    out = append_u64(content, sizeof(content), out, (u64)gui_packages_installed);
    out = append_string(content, sizeof(content), out, "\npackages_total=");
    out = append_u64(content, sizeof(content), out, (u64)gui_packages_total);
    out = append_string(content, sizeof(content), out, "\npackage=");
    out = append_string(content, sizeof(content), out, gui_current_package);
    append_string(content, sizeof(content), out, "\n");
    if (!write_text_file_mode(GUI_INSTALL_PROGRESS_TMP_PATH, content, 0644)) return;
    ksys(SYS_rename, (long)GUI_INSTALL_PROGRESS_TMP_PATH, (long)GUI_INSTALL_PROGRESS_PATH, 0, 0, 0, 0);
}

static void write_gui_package_progress(int installed, int total, const char *name, int completed) {
    char message[256];
    size_t out = 0;
    int percent = total > 0 ? 45 + (installed * 35 / total) : 45;
    gui_packages_installed = installed;
    gui_packages_total = total;
    copy_string(gui_current_package, sizeof(gui_current_package), name ? name : "");
    out = append_string(message, sizeof(message), out,
                        completed ? "패키지 설치 완료 " : "패키지 설치 중 ");
    out = append_u64(message, sizeof(message), out, (u64)installed);
    out = append_string(message, sizeof(message), out, "/");
    out = append_u64(message, sizeof(message), out, (u64)total);
    out = append_string(message, sizeof(message), out, completed ? ": " : " 완료: ");
    append_string(message, sizeof(message), out, name ? name : "");
    write_gui_install_progress("running", percent, "패키지 설치", message);
}

static int append_text_file_mode(const char *path, const char *text, long mode) {
    int fd = kopen_mode(path, O_WRONLY | O_CREAT | O_APPEND, mode);
    if (fd < 0) {
        return 0;
    }
    int ok = write_all(fd, text);
    if (ksys(SYS_chmod, (long)path, mode, 0, 0, 0, 0) < 0) ok = 0;
    return finish_written_file(fd, ok);
}

static void make_symlink(const char *target, const char *linkpath) {
    ksys(SYS_symlink, (long)target, (long)linkpath, 0, 0, 0, 0);
}

static void chmod_path(const char *path, long mode) {
    ksys(SYS_chmod, (long)path, mode, 0, 0, 0, 0);
}

static void chown_path(const char *path, long uid, long gid) {
    ksys(SYS_chown, (long)path, uid, gid, 0, 0, 0);
}

static int copy_file(const char *source_path, const char *dest_path) {
    int source = kopen(source_path, O_RDONLY);
    if (source < 0) {
        say("Cannot open source file: ");
        say(source_path);
        say("\n");
        return 0;
    }
    int dest = kopen_mode(dest_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (dest < 0) {
        say("Cannot create destination file: ");
        say(dest_path);
        say("\n");
        kclose(source);
        return 0;
    }
    for (;;) {
        long got = ksys(SYS_read, source, (long)copy_buffer, sizeof(copy_buffer), 0, 0, 0);
        if (got == -EINTR) continue;
        if (got == 0) {
            break;
        }
        if (got < 0) {
            kclose(source);
            kclose(dest);
            return 0;
        }
        long left = got;
        char *ptr = copy_buffer;
        while (left > 0) {
            long written = ksys(SYS_write, dest, (long)ptr, left, 0, 0, 0);
            if (written == -EINTR) continue;
            if (written <= 0) {
                kclose(source);
                kclose(dest);
                return 0;
            }
            ptr += written;
            left -= written;
        }
    }
    int ok = kclose(source);
    return finish_written_file(dest, ok);
}

static void sleep_msec(long msec) {
    struct ktimespec ts;
    ts.tv_sec = msec / 1000;
    ts.tv_nsec = (msec % 1000) * 1000000L;
    ksys(SYS_nanosleep, (long)&ts, 0, 0, 0, 0, 0);
}

static int run_program(const char *path, char **argv) {
    static char *envp[] = {
        "PATH=/bin:/sbin:/usr/bin:/usr/sbin",
        "HOME=/",
        "TERM=linux",
        "LANG=C",
        NULL,
    };
    long pid = ksys(SYS_fork, 0, 0, 0, 0, 0, 0);
    if (pid < 0) {
        say("fork failed\n");
        return 1;
    }
    if (pid == 0) {
        ksys(SYS_execve, (long)path, (long)argv, (long)envp, 0, 0, 0);
        say("exec failed: ");
        say(path);
        say("\n");
        ksys(SYS_exit, 127, 0, 0, 0, 0, 0);
        for (;;) {
        }
    }

    int status = 0;
    for (;;) {
        long waited = ksys(SYS_wait4, pid, (long)&status, 0, 0, 0, 0);
        if (waited >= 0) {
            break;
        }
        if (waited != -EINTR) {
            return 1;
        }
    }
    return status == 0 ? 0 : 1;
}

static long spawn_graphical_program(const char *path, char **argv) {
    static char *envp[] = {
        "PATH=/bin:/sbin:/usr/bin:/usr/sbin",
        "HOME=/root",
        "TERM=xterm-256color",
        "LANG=C.UTF-8",
        "LC_ALL=C.UTF-8",
        "XDG_RUNTIME_DIR=/run/kiki-wayland",
        "GDK_BACKEND=wayland",
        "GSK_RENDERER=cairo",
        "LIBSEAT_BACKEND=builtin",
        "WLR_BACKENDS=drm,libinput",
        // The installer needs only a small 2D UI.  Pixman renders into the DRM
        // dumb buffers supported by scanout-only devices such as hyperv_drm,
        // avoiding a GLES2/GBM session which can stay alive without ever
        // replacing the firmware console on a Gen-2 Hyper-V guest.
        "WLR_RENDERER=pixman",
        "WLR_RENDERER_ALLOW_SOFTWARE=1",
        "XKB_DEFAULT_LAYOUT=kr",
        "FONTCONFIG_PATH=/etc/fonts",
        "KIKI_INSTALLER_TUI=/usr/bin/kiki-installer-tui",
        "KIKI_INSTALLER_FRONTEND=gtk",
        NULL,
    };
    long pid = ksys(SYS_fork, 0, 0, 0, 0, 0, 0);
    if (pid < 0) {
        say("graphical installer fork failed\n");
        return -1;
    }
    if (pid == 0) {
        int log_fd = kopen_mode("/run/kiki/gui-installer.log", O_WRONLY | O_CREAT | O_TRUNC, 0644);
        if (log_fd >= 0) {
            ksys(SYS_dup2, log_fd, STDOUT_FILENO, 0, 0, 0, 0);
            ksys(SYS_dup2, log_fd, STDERR_FILENO, 0, 0, 0, 0);
            if (log_fd > STDERR_FILENO) {
                ksys(SYS_close, log_fd, 0, 0, 0, 0, 0);
            }
        }
        ksys(SYS_execve, (long)path, (long)argv, (long)envp, 0, 0, 0);
        say("graphical installer exec failed: ");
        say(path);
        say("\n");
        ksys(SYS_exit, 127, 0, 0, 0, 0, 0);
        for (;;) {
        }
    }
    return pid;
}

static int poll_graphical_program(long pid, int *exit_status) {
    int status = 0;
    long waited = ksys(SYS_wait4, pid, (long)&status, WNOHANG, 0, 0, 0);
    if (waited == 0) return 0;
    if (waited < 0) {
        if (waited == -EINTR) return 0;
        if (exit_status) *exit_status = 1;
        return -1;
    }
    if ((status & 0x7f) == 0) {
        if (exit_status) *exit_status = (status >> 8) & 0xff;
    } else {
        if (exit_status) *exit_status = 128 + (status & 0x7f);
    }
    return 1;
}

static int run_chroot_program_input(const char *root, const char *path, char **argv, const char *input) {
    static char *envp[] = {
        "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME=/",
        "TERM=linux",
        "LANG=C",
        NULL,
    };
    int pipes[2] = {-1, -1};
    int has_input = input && input[0];
    if (has_input && ksys(SYS_pipe, (long)pipes, 0, 0, 0, 0, 0) < 0) {
        say("pipe failed\n");
        return 1;
    }
    long pid = ksys(SYS_fork, 0, 0, 0, 0, 0, 0);
    if (pid < 0) {
        if (has_input) {
            kclose(pipes[0]);
            kclose(pipes[1]);
        }
        say("fork failed\n");
        return 1;
    }
    if (pid == 0) {
        if (has_input) {
            kclose(pipes[1]);
            if (ksys(SYS_dup2, pipes[0], STDIN_FILENO, 0, 0, 0, 0) < 0) {
                say("Cannot attach child input pipe.\n");
                ksys(SYS_exit, 126, 0, 0, 0, 0, 0);
                for (;;) { }
            }
            if (pipes[0] > STDERR_FILENO) {
                kclose(pipes[0]);
            }
        }
        if (ksys(SYS_chroot, (long)root, 0, 0, 0, 0, 0) < 0 || ksys(SYS_chdir, (long)"/", 0, 0, 0, 0, 0) < 0) {
            say("chroot failed: ");
            say(root);
            say("\n");
            ksys(SYS_exit, 126, 0, 0, 0, 0, 0);
        }
        ksys(SYS_execve, (long)path, (long)argv, (long)envp, 0, 0, 0);
        say("exec failed in target root: ");
        say(path);
        say("\n");
        ksys(SYS_exit, 127, 0, 0, 0, 0, 0);
        for (;;) {
        }
    }

    int input_ok = 1;
    if (has_input) {
        if (!kclose(pipes[0])) input_ok = 0;
        if (!write_all(pipes[1], input)) input_ok = 0;
        if (!kclose(pipes[1])) input_ok = 0;
    }

    int status = 0;
    for (;;) {
        long waited = ksys(SYS_wait4, pid, (long)&status, 0, 0, 0, 0);
        if (waited >= 0) {
            break;
        }
        if (waited != -EINTR) {
            return 1;
        }
    }
    return input_ok && status == 0 ? 0 : 1;
}

static int run_chroot_program(const char *root, const char *path, char **argv) {
    return run_chroot_program_input(root, path, argv, "");
}

static int mount_one(const char *type, const char *target, const char *source, unsigned long flags, const char *data) {
    mkdir_one(target, 0755);
    if (ksys(SYS_mount, (long)source, (long)target, (long)type, (long)flags, (long)data, 0) < 0) {
        return 0;
    }
    return 1;
}

static int service_devtmpfs = 0;
static int service_devshm = 0;
static int service_proc = 0;
static int service_sysfs = 0;
static int service_console = 0;

static void setup_mounts(void) {
    mkdir_one("/dev", 0755);
    mkdir_one("/proc", 0755);
    mkdir_one("/run", 0755);
    mkdir_one("/sys", 0755);
    mkdir_one("/tmp", 01777);
    service_devtmpfs = mount_one("devtmpfs", "/dev", "devtmpfs", 0, "mode=0755");
    // Wayland/wlroots creates the compiled keyboard map with shm_open().
    // A syscall-only initramfs does not get systemd's dev-shm.mount, so mount
    // it explicitly after devtmpfs has replaced the initial /dev directory.
    service_devshm = mount_one("tmpfs", "/dev/shm", "tmpfs", 0, "mode=1777");
    attach_console();
    service_console = 1;
    service_proc = mount_one("proc", "/proc", "proc", 0, "");
    service_sysfs = mount_one("sysfs", "/sys", "sysfs", 0, "");
}

static void logo(void) {
    say("\033[2J\033[H");
    say(" _  ___ _  ___ ___   ___  ____  \n");
    say("| |/ (_) |/ (_) _ \\ / _ \\/ ___| \n");
    say("| ' /| | ' /| | | | | | |\\___ \\ \n");
    say("| . \\| | . \\| |_| | |_| |___) |\n");
    say("|_|\\_\\_|_|\\_\\___/ \\___/|____/ \n");
    say("\n");
#ifdef KIKI_ENABLE_INSTALLER
    say("KIKI OS stage-1 installer\n");
#elif defined(KIKI_INSTALLED_STAGE1)
    say("KIKI OS installed systemd handoff\n");
#else
    say("KIKI OS boot smoke media\n");
#endif
    say("=========================\n\n");
}

static void fd_zero(unsigned long *set, size_t count) {
    for (size_t i = 0; i < count; i++) {
        set[i] = 0;
    }
}

static void fd_set_one(unsigned long *set, int fd) {
    set[(unsigned long)fd / (8 * sizeof(unsigned long))] |= 1UL << ((unsigned long)fd % (8 * sizeof(unsigned long)));
}

static int fd_is_set(unsigned long *set, int fd) {
    return (set[(unsigned long)fd / (8 * sizeof(unsigned long))] & (1UL << ((unsigned long)fd % (8 * sizeof(unsigned long))))) != 0;
}

#define KIKI_CONSOLE_INPUTS 4

static long console_termios(int fd, long request, struct kiki_termios *settings);

static int open_console_inputs(int fds[KIKI_CONSOLE_INPUTS]) {
    int count = 0;
    fds[count++] = STDIN_FILENO;
    const char *targets[] = {"/dev/tty0", "/dev/console", "/dev/ttyS0", NULL};
    for (int i = 0; targets[i] && count < KIKI_CONSOLE_INPUTS; i++) {
        int fd = kopen(targets[i], O_RDONLY | O_NOCTTY | O_NONBLOCK);
        if (fd >= 0 && kstrcmp(targets[i], "/dev/ttyS0") == 0) {
            /* An unconnected Hyper-V COM port can open but return EIO. */
            struct kiki_termios settings;
            if (console_termios(fd, KIKI_TCGETS, &settings) == -EIO) {
                kclose(fd);
                continue;
            }
        }
        if (fd >= 0) fds[count++] = fd;
    }
    return count;
}

static void close_console_inputs(const int *fds, int count) {
    for (int i = 1; i < count; i++) kclose(fds[i]);
}

static int read_console_line(const int *fds, int count, char *buffer, size_t size) {
    if (!size) return -1;
    buffer[0] = 0;
    size_t used = 0;
    for (;;) {
        unsigned long set[16];
        fd_zero(set, 16);
        int max_fd = -1;
        for (int i = 0; i < count; i++) {
            fd_set_one(set, fds[i]);
            if (fds[i] > max_fd) {
                max_fd = fds[i];
            }
        }

        long selected = ksys(SYS_select, max_fd + 1, (long)set, 0, 0, 0, 0);
        if (selected < 0) {
            if (selected == -EINTR) {
                continue;
            }
            break;
        }

        for (int i = 0; i < count; i++) {
            if (!fd_is_set(set, fds[i])) {
                continue;
            }
            char ch = 0;
            long got = ksys(SYS_read, fds[i], (long)&ch, 1, 0, 0, 0);
            if (got <= 0) {
                continue;
            }
            if (ch == '\n' || ch == '\r') {
                buffer[used] = 0;
                return 0;
            }
            if ((ch == '\b' || ch == 127) && used > 0) {
                buffer[--used] = 0;
                continue;
            }
            if (used + 1 < size) {
                buffer[used++] = ch;
                buffer[used] = 0;
            }
        }
    }


    return -1;
}

static int read_line(char *buffer, size_t size) {
    int fds[KIKI_CONSOLE_INPUTS];
    int count = open_console_inputs(fds);
    int result = read_console_line(fds, count, buffer, size);
    close_console_inputs(fds, count);
    return result;
}

static long console_termios(int fd, long request, struct kiki_termios *settings) {
    long result;
    do {
        result = ksys(SYS_ioctl, fd, request, (long)settings, 0, 0, 0);
    } while (result == -EINTR);
    return result;
}

static int read_confirmed_password(char *password, size_t size) {
    int fds[KIKI_CONSOLE_INPUTS];
    struct kiki_termios saved[KIKI_CONSOLE_INPUTS];
    int terminal[KIKI_CONSOLE_INPUTS] = {0};
    int changed[KIKI_CONSOLE_INPUTS] = {0};
    char input[128], confirmation[128];
    int count = open_console_inputs(fds);
    const char *error = "Could not disable terminal echo. Installation cancelled.\n";
    password[0] = 0;

    /* Save every setting before changing any. Console paths can alias the same tty. */
    for (int i = 0; i < count; i++) {
        long result = console_termios(fds[i], KIKI_TCGETS, &saved[i]);
        if (result < 0 && result != -ENOTTY) goto restore;
        terminal[i] = result == 0;
    }
    for (int i = 0; i < count; i++) {
        if (!terminal[i] || !(saved[i].local_flags & (KIKI_ECHO | KIKI_ECHONL))) continue;
        struct kiki_termios hidden = saved[i];
        hidden.local_flags &= ~(KIKI_ECHO | KIKI_ECHONL);
        if (console_termios(fds[i], KIKI_TCSETS, &hidden) != 0) goto restore;
        changed[i] = 1;
    }

    say("Admin password (8 to 95 bytes): ");
    int result = read_console_line(fds, count, input, sizeof(input));
    say("\n");
    if (result != 0 || kstrlen(input) < 8 || kstrlen(input) >= size) {
        error = "Invalid admin password length. Installation cancelled.\n";
        goto restore;
    }
    say("Confirm admin password: ");
    result = read_console_line(fds, count, confirmation, sizeof(confirmation));
    say("\n");
    if (result != 0 || kstrcmp(input, confirmation) != 0) {
        error = "Password confirmation did not match. Installation cancelled.\n";
        goto restore;
    }
    error = NULL;

restore:
    for (int i = count - 1; i >= 0; i--) {
        if (changed[i] && console_termios(fds[i], KIKI_TCSETS, &saved[i]) != 0)
            error = "Could not restore terminal settings. Installation cancelled.\n";
    }
    close_console_inputs(fds, count);
    if (error) {
        say(error);
        return 0;
    }
    copy_string(password, size, input);
    return 1;
}

static void tui_clear(void) {
    say("\033[2J\033[H");
}

static void tui_header(const char *title) {
    tui_clear();
    say("KIKI OS Scratch Pad TUI\n");
    say("=====================\n");
    say(title);
    say("\n\n");
}

static void tui_wait(void) {
    char ignored[8];
    say("\nPress Enter to return to the installer menu...");
    read_line(ignored, sizeof(ignored));
}

static int is_candidate_disk(const char *name) {
    return !(starts_with(name, "loop") || starts_with(name, "ram") || starts_with(name, "sr") || starts_with(name, "fd"));
}

static int is_forbidden_install_target(const char *path) {
    return contains(path, "/dev/sr") || contains(path, "/dev/loop") || contains(path, "/dev/ram");
}

static void path3(char *out, size_t out_size, const char *a, const char *b, const char *c) {
    size_t pos = 0;
    pos = append_string(out, out_size, pos, a);
    pos = append_string(out, out_size, pos, b);
    append_string(out, out_size, pos, c);
}

static int file_exists(const char *path);

static int read_text_file(const char *path, char *buffer, size_t size) {
    if (size == 0) {
        return 0;
    }
    int fd = kopen(path, O_RDONLY);
    if (fd < 0) {
        buffer[0] = 0;
        return 0;
    }
    long got = ksys(SYS_read, fd, (long)buffer, (long)(size - 1), 0, 0, 0);
    kclose(fd);
    if (got <= 0) {
        buffer[0] = 0;
        return 0;
    }
    while (got > 0 && (buffer[got - 1] == '\n' || buffer[got - 1] == '\r' || buffer[got - 1] == ' ' || buffer[got - 1] == '\t')) {
        got--;
    }
    buffer[got] = 0;
    return 1;
}

static const char *base_name(const char *path) {
    const char *base = path;
    for (const char *p = path; *p; p++) {
        if (*p == '/') {
            base = p + 1;
        }
    }
    return base;
}

static int read_block_sectors(const char *target, u64 *out_sectors) {
    char path[256];
    char buffer[64];
    const char *name = base_name(target);
    path3(path, sizeof(path), "/sys/class/block/", name, "/size");
    if (!read_text_file(path, buffer, sizeof(buffer))) {
        path3(path, sizeof(path), "/sys/block/", name, "/size");
        if (!read_text_file(path, buffer, sizeof(buffer))) {
            return 0;
        }
    }
    *out_sectors = parse_u64(buffer);
    return *out_sectors > 0;
}

static int is_partition_path(const char *target) {
    char path[256];
    const char *name = base_name(target);
    path3(path, sizeof(path), "/sys/class/block/", name, "/partition");
    return file_exists(path);
}

static int is_whole_disk_path(const char *target) {
    char path[256];
    const char *name = base_name(target);
    if (!starts_with(target, "/dev/") || is_forbidden_install_target(target)) {
        return 0;
    }
    path3(path, sizeof(path), "/sys/block/", name, "/size");
    if (!file_exists(path)) {
        return 0;
    }
    return !is_partition_path(target);
}

static u64 read_mem_total_mib(void) {
    char buffer[512];
    if (!read_text_file("/proc/meminfo", buffer, sizeof(buffer))) {
        return 0;
    }
    const char *needle = "MemTotal:";
    for (char *p = buffer; *p; p++) {
        if (!starts_with(p, needle)) {
            continue;
        }
        p += kstrlen(needle);
        while (*p == ' ' || *p == '\t') {
            p++;
        }
        return parse_u64(p) / 1024ULL;
    }
    return 0;
}

static void put_le32(unsigned char *out, u64 value) {
    out[0] = (unsigned char)(value & 0xff);
    out[1] = (unsigned char)((value >> 8) & 0xff);
    out[2] = (unsigned char)((value >> 16) & 0xff);
    out[3] = (unsigned char)((value >> 24) & 0xff);
}

static void write_mbr_entry(unsigned char *entry, unsigned char type, u64 start, u64 sectors) {
    entry[0] = 0x00;
    entry[1] = 0xfe;
    entry[2] = 0xff;
    entry[3] = 0xff;
    entry[4] = type;
    entry[5] = 0xfe;
    entry[6] = 0xff;
    entry[7] = 0xff;
    put_le32(entry + 8, start);
    put_le32(entry + 12, sectors);
}

static void calculate_auto_partition_layout(u64 total_mib, u64 mem_mib, int omit_swap, u64 *esp_mib, u64 *swap_mib, u64 *root_mib) {
    u64 root_min_mib = 2048ULL;
    u64 reserve_mib = 2ULL;
    u64 desired_swap = mem_mib ? mem_mib * 2ULL : 1024ULL;
    *esp_mib = total_mib >= 8192ULL ? 768ULL : 512ULL;
    if (omit_swap) {
        *swap_mib = 0;
        *root_mib = total_mib > *esp_mib + reserve_mib ? total_mib - *esp_mib - reserve_mib : 0;
        return;
    }
    if (desired_swap < 512ULL) {
        desired_swap = 512ULL;
    }
    if (desired_swap > 16384ULL) {
        desired_swap = 16384ULL;
    }
    if (total_mib <= *esp_mib + root_min_mib + reserve_mib) {
        *swap_mib = 0;
        *root_mib = 0;
        return;
    }
    u64 available_for_swap = total_mib - *esp_mib - root_min_mib - reserve_mib;
    *swap_mib = desired_swap <= available_for_swap ? desired_swap : available_for_swap;
    if (*swap_mib < 512ULL) {
        *swap_mib = 0;
    }
    *root_mib = total_mib - *esp_mib - *swap_mib - reserve_mib;
}

static void show_auto_partition_layout(const char *target, const char *esp_part, const char *swap_part, const char *root_part, u64 disk_mib, u64 mem_mib, u64 esp_mib, u64 swap_mib, u64 root_mib, int omit_swap) {
    char line[256];
    size_t out = 0;
    say("\nAutomatic partition plan\n");
    say("------------------------\n");
    out = append_string(line, sizeof(line), out, "target disk: ");
    out = append_string(line, sizeof(line), out, target);
    out = append_string(line, sizeof(line), out, " (");
    out = append_u64(line, sizeof(line), out, disk_mib);
    append_string(line, sizeof(line), out, " MiB)\n");
    say(line);
    out = 0;
    out = append_string(line, sizeof(line), out, "memory: ");
    out = append_u64(line, sizeof(line), out, mem_mib);
    append_string(line, sizeof(line), out, " MiB, swap target: memory x2 capped at 16384 MiB\n");
    say(line);
    out = 0;
    out = append_string(line, sizeof(line), out, "  1) ");
    out = append_string(line, sizeof(line), out, esp_part);
    out = append_string(line, sizeof(line), out, "  EFI/FAT32  ");
    out = append_u64(line, sizeof(line), out, esp_mib);
    append_string(line, sizeof(line), out, " MiB\n");
    say(line);
    if (swap_mib > 0) {
        out = 0;
        out = append_string(line, sizeof(line), out, "  2) ");
        out = append_string(line, sizeof(line), out, swap_part);
        out = append_string(line, sizeof(line), out, "  Linux swap ");
        out = append_u64(line, sizeof(line), out, swap_mib);
        append_string(line, sizeof(line), out, " MiB\n");
        say(line);
        out = 0;
        out = append_string(line, sizeof(line), out, "  3) ");
        out = append_string(line, sizeof(line), out, root_part);
        out = append_string(line, sizeof(line), out, "  ext4 root  ");
        out = append_u64(line, sizeof(line), out, root_mib);
        append_string(line, sizeof(line), out, " MiB\n");
        say(line);
    } else {
        out = 0;
        out = append_string(line, sizeof(line), out, "  2) ");
        out = append_string(line, sizeof(line), out, root_part);
        out = append_string(line, sizeof(line), out, "  ext4 root  ");
        out = append_u64(line, sizeof(line), out, root_mib);
        append_string(line, sizeof(line), out, " MiB\n");
        say(line);
        if (omit_swap) {
            say("  swap omitted by Kubernetes profile policy.\n");
        } else {
            say("  swap omitted because the disk is too small for a useful swap partition.\n");
        }
    }
}

static int write_guided_gpt(const char *target, int omit_swap, u64 *esp_start, u64 *esp_sectors, u64 *swap_start, u64 *swap_sectors, u64 *root_start, u64 *root_sectors, u64 *disk_mib, u64 *mem_mib, u64 *esp_mib, u64 *swap_mib, u64 *root_mib) {
    u64 total_sectors = 0;
    if (!read_block_sectors(target, &total_sectors)) {
        say("Cannot read target disk size from sysfs.\n");
        return 0;
    }
    *disk_mib = total_sectors / 2048ULL;
    *mem_mib = read_mem_total_mib();
    calculate_auto_partition_layout(*disk_mib, *mem_mib, omit_swap, esp_mib, swap_mib, root_mib);
    if (*root_mib < 2048ULL) {
        say("Target disk is too small; need at least about 3 GiB for ESP + root.\n");
        return 0;
    }

    *esp_start = 2048ULL;
    *esp_sectors = *esp_mib * 2048ULL;
    *swap_start = *esp_start + *esp_sectors;
    *swap_sectors = *swap_mib * 2048ULL;
    *root_start = *swap_start + *swap_sectors;
    if (total_sectors <= *root_start + 2048ULL) {
        say("Target disk has no room for root partition.\n");
        return 0;
    }
    *root_sectors = total_sectors - *root_start - 2048ULL;

    char esp_text[32], swap_text[32];
    append_u64(esp_text, sizeof(esp_text), 0, *esp_mib);
    append_u64(swap_text, sizeof(swap_text), 0, *swap_mib);
    char *argv[] = {"/usr/bin/python3", "-B", "/usr/lib/kiki-installer/ki2disk.py",
                    "--disk", (char *)target, "--esp-mib", esp_text, "--swap-mib", swap_text, NULL};
    return run_program("/usr/bin/python3", argv) == 0;
}

static void partition_path(const char *target, int partno, char *out, size_t out_size) {
    size_t pos = 0;
    const char *base = base_name(target);
    pos = append_string(out, out_size, pos, target);
    size_t len = kstrlen(base);
    if (len > 0 && base[len - 1] >= '0' && base[len - 1] <= '9') {
        pos = append_string(out, out_size, pos, "p");
    }
    append_u64(out, out_size, pos, (u64)partno);
}

static int wait_for_file(const char *path) {
    for (int i = 0; i < 50; i++) {
        if (file_exists(path)) {
            return 1;
        }
        sleep_msec(100);
    }
    return 0;
}

static u64 disk_size_bytes(const char *name) {
    char path[256];
    char buffer[64];
    path3(path, sizeof(path), "/sys/block/", name, "/size");
    int fd = kopen(path, O_RDONLY);
    if (fd < 0) {
        return 0;
    }
    long got = ksys(SYS_read, fd, (long)buffer, sizeof(buffer) - 1, 0, 0, 0);
    kclose(fd);
    if (got <= 0) {
        return 0;
    }
    buffer[got] = 0;
    return parse_u64(buffer) * 512ULL;
}

static void list_disks(void) {
    int fd = kopen("/sys/block", O_RDONLY | O_DIRECTORY);
    if (fd < 0) {
        say("Cannot read /sys/block.\n");
        return;
    }

    char buf[4096];
    say("Candidate target disks:\n");
    for (;;) {
        long got = ksys(SYS_getdents64, fd, (long)buf, sizeof(buf), 0, 0, 0);
        if (got <= 0) {
            break;
        }
        long pos = 0;
        while (pos < got) {
            struct linux_dirent64 *entry = (struct linux_dirent64 *)(buf + pos);
            const char *name = entry->d_name;
            if (name[0] != '.' && is_candidate_disk(name)) {
                char line[256];
                size_t out = 0;
                out = append_string(line, sizeof(line), out, "  /dev/");
                out = append_string(line, sizeof(line), out, name);
                out = append_string(line, sizeof(line), out, "  ");
                out = append_u64(line, sizeof(line), out, disk_size_bytes(name) / 1024ULL / 1024ULL);
                append_string(line, sizeof(line), out, " MiB\n");
                say(line);
            }
            pos += entry->d_reclen;
        }
    }
    kclose(fd);
}

static int find_default_install_disk(char *out, size_t out_size) {
    int fd = kopen("/sys/block", O_RDONLY | O_DIRECTORY);
    if (fd < 0) {
        return 0;
    }

    char buf[4096];
    char best[96];
    u64 best_mib = 0;
    best[0] = 0;
    for (;;) {
        long got = ksys(SYS_getdents64, fd, (long)buf, sizeof(buf), 0, 0, 0);
        if (got <= 0) {
            break;
        }
        long pos = 0;
        while (pos < got) {
            struct linux_dirent64 *entry = (struct linux_dirent64 *)(buf + pos);
            const char *name = entry->d_name;
            if (name[0] != '.' && is_candidate_disk(name)) {
                u64 mib = disk_size_bytes(name) / 1024ULL / 1024ULL;
                if (mib >= 3072ULL && mib > best_mib) {
                    best_mib = mib;
                    copy_string(best, sizeof(best), name);
                }
            }
            pos += entry->d_reclen;
        }
    }
    kclose(fd);
    if (!best[0]) {
        return 0;
    }
    size_t pos = 0;
    pos = append_string(out, out_size, pos, "/dev/");
    append_string(out, out_size, pos, best);
    return 1;
}

static int get_default_install_disk(char *out, size_t out_size) {
    if (preferred_install_disk[0] && is_whole_disk_path(preferred_install_disk)) {
        copy_string(out, out_size, preferred_install_disk);
        return 1;
    }
    return find_default_install_disk(out, out_size);
}

static void remember_preferred_install_disk(const char *target) {
    if (target && target[0] && is_whole_disk_path(target)) {
        copy_string(preferred_install_disk, sizeof(preferred_install_disk), target);
    }
}

static int file_exists(const char *path) {
    int fd = kopen(path, O_RDONLY);
    if (fd < 0) {
        return 0;
    }
    kclose(fd);
    return 1;
}

static int remember_install_image(const char *path, char *out, size_t out_size) {
    if (!file_exists(path)) {
        return 0;
    }
    copy_string(out, out_size, path);
    return 1;
}

static int remember_media_root(const char *root, char *out, size_t out_size) {
    char path[384];
    path3(path, sizeof(path), root, "/manifest.json", "");
    if (file_exists(path)) {
        copy_string(out, out_size, root);
        return 1;
    }
    path3(path, sizeof(path), root, "/kiki/repo/index.x86_64.json", "");
    if (file_exists(path)) {
        copy_string(out, out_size, root);
        return 1;
    }
    path3(path, sizeof(path), root, "/install/kiki-stage1.img", "");
    if (file_exists(path)) {
        copy_string(out, out_size, root);
        return 1;
    }
    return 0;
}

static int try_mount_media_root(const char *device, char *out, size_t out_size) {
    mkdir_one("/run/install-media", 0755);
    int mounted_here = 0;
    long mounted = ksys(SYS_mount, (long)device, (long)"/run/install-media", (long)"iso9660", MS_RDONLY, (long)"", 0);
    if (mounted < 0) {
        if (mounted != -EBUSY) {
            return 0;
        }
    } else {
        mounted_here = 1;
    }
    if (remember_media_root("/run/install-media", out, out_size)) {
        return 1;
    }
    if (mounted_here) {
        ksys(SYS_umount2, (long)"/run/install-media", 0, 0, 0, 0, 0);
    }
    return 0;
}

static int find_install_media_root(char *out, size_t out_size) {
    if (remember_media_root("/run/install-media", out, out_size)) {
        return 1;
    }

    const char *fixed[] = {"/dev/cdrom", "/dev/sr0", "/dev/sr1", "/dev/sr2", "/dev/sr3", "/dev/hdc", "/dev/hdd", NULL};
    for (int i = 0; fixed[i]; i++) {
        if (try_mount_media_root(fixed[i], out, out_size)) {
            return 1;
        }
    }

    int fd = kopen("/sys/block", O_RDONLY | O_DIRECTORY);
    if (fd < 0) {
        return 0;
    }
    char buf[4096];
    int found = 0;
    for (;;) {
        long got = ksys(SYS_getdents64, fd, (long)buf, sizeof(buf), 0, 0, 0);
        if (got <= 0) {
            break;
        }
        long pos = 0;
        while (pos < got) {
            struct linux_dirent64 *entry = (struct linux_dirent64 *)(buf + pos);
            if (starts_with(entry->d_name, "sr")) {
                char dev[320];
                path3(dev, sizeof(dev), "/dev/", entry->d_name, "");
                if (try_mount_media_root(dev, out, out_size)) {
                    found = 1;
                    break;
                }
            }
            pos += entry->d_reclen;
        }
        if (found) {
            break;
        }
    }
    kclose(fd);
    return found;
}

static int try_mount_install_media(const char *device, char *out, size_t out_size) {
    mkdir_one("/run/install-media", 0755);
    int mounted_here = 0;
    long mounted = ksys(SYS_mount, (long)device, (long)"/run/install-media", (long)"iso9660", MS_RDONLY, (long)"", 0);
    if (mounted < 0) {
        if (mounted != -EBUSY) {
            return 0;
        }
    } else {
        mounted_here = 1;
    }
    if (remember_install_image("/run/install-media/install/kiki-stage1.img", out, out_size)) {
        return 1;
    }
    if (mounted_here) {
        ksys(SYS_umount2, (long)"/run/install-media", 0, 0, 0, 0, 0);
    }
    return 0;
}

static int find_install_image(char *out, size_t out_size) {
    if (remember_install_image("/install/kiki-stage1.img", out, out_size)) {
        return 1;
    }
    if (remember_install_image("/run/install-media/install/kiki-stage1.img", out, out_size)) {
        return 1;
    }

    const char *fixed[] = {"/dev/cdrom", "/dev/sr0", "/dev/sr1", "/dev/sr2", "/dev/sr3", "/dev/hdc", "/dev/hdd", NULL};
    for (int i = 0; fixed[i]; i++) {
        if (try_mount_install_media(fixed[i], out, out_size)) {
            return 1;
        }
    }

    int fd = kopen("/sys/block", O_RDONLY | O_DIRECTORY);
    if (fd < 0) {
        return 0;
    }
    char buf[4096];
    int found = 0;
    for (;;) {
        long got = ksys(SYS_getdents64, fd, (long)buf, sizeof(buf), 0, 0, 0);
        if (got <= 0) {
            break;
        }
        long pos = 0;
        while (pos < got) {
            struct linux_dirent64 *entry = (struct linux_dirent64 *)(buf + pos);
            if (starts_with(entry->d_name, "sr")) {
                char dev[320];
                path3(dev, sizeof(dev), "/dev/", entry->d_name, "");
                if (try_mount_install_media(dev, out, out_size)) {
                    found = 1;
                    break;
                }
            }
            pos += entry->d_reclen;
        }
        if (found) {
            break;
        }
    }
    kclose(fd);
    return found;
}

static int copy_image_to_disk(const char *image, const char *target) {
    int source = kopen(image, O_RDONLY);
    if (source < 0) {
        say("Cannot open install image: ");
        say(image);
        say("\n");
        return 1;
    }
    int dest = kopen(target, O_WRONLY);
    if (dest < 0) {
        say("Cannot open target: ");
        say(target);
        say("\n");
        kclose(source);
        return 1;
    }

    u64 total = 0;
    u64 next_report = 64ULL * 1024ULL * 1024ULL;
    for (;;) {
        long got = ksys(SYS_read, source, (long)copy_buffer, sizeof(copy_buffer), 0, 0, 0);
        if (got == 0) {
            break;
        }
        if (got < 0) {
            say("Read from source media failed.\n");
            kclose(source);
            kclose(dest);
            return 1;
        }
        long left = got;
        char *ptr = copy_buffer;
        while (left > 0) {
            long written = ksys(SYS_write, dest, (long)ptr, left, 0, 0, 0);
            if (written <= 0) {
                say("Write to target disk failed.\n");
                kclose(source);
                kclose(dest);
                return 1;
            }
            ptr += written;
            left -= written;
        }
        total += (u64)got;
        if (total >= next_report) {
            char line[128];
            size_t out = 0;
            out = append_string(line, sizeof(line), out, "Copied ");
            out = append_u64(line, sizeof(line), out, total / 1024ULL / 1024ULL);
            append_string(line, sizeof(line), out, " MiB...\n");
            say(line);
            next_report += 64ULL * 1024ULL * 1024ULL;
        }
    }

    ksys(SYS_fsync, dest, 0, 0, 0, 0, 0);
    kclose(source);
    kclose(dest);

    char line[160];
    size_t out = 0;
    out = append_string(line, sizeof(line), out, "Install copy complete: ");
    out = append_u64(line, sizeof(line), out, total / 1024ULL / 1024ULL);
    append_string(line, sizeof(line), out, " MiB written.\n");
    say(line);
    return 0;
}

static void smoke_status(void) {
    say("kernel: online\n");
    say("initramfs: online\n");
    say("init: /init handoff completed\n\n");
}

static void show_cmdline(void) {
    int fd = kopen("/proc/cmdline", O_RDONLY);
    if (fd >= 0) {
        char buffer[1024];
        long got = ksys(SYS_read, fd, (long)buffer, sizeof(buffer) - 1, 0, 0, 0);
        kclose(fd);
        if (got > 0) {
            buffer[got] = 0;
            say("cmdline: ");
            say(buffer);
            say("\n");
        }
    }
}

static void service_line(const char *name, int ok) {
    say(ok ? "[ OK ] " : "[FAIL] ");
    say(name);
    say("\n");
}

static void show_services(void) {
    say("basic services:\n");
    service_line("devtmpfs on /dev", service_devtmpfs);
    service_line("tmpfs on /dev/shm", service_devshm);
    service_line("console attached", service_console);
    service_line("procfs on /proc", service_proc);
    service_line("sysfs on /sys", service_sysfs);
    service_line("runtime directories /run /tmp", 1);
    say("\n");
}

static void show_file(const char *label, const char *path) {
    int fd = kopen(path, O_RDONLY);
    if (fd < 0) {
        say("Cannot open ");
        say(path);
        say("\n");
        return;
    }
    if (label && label[0]) {
        say(label);
        say(":\n");
    }
    char buffer[768];
    for (;;) {
        long got = ksys(SYS_read, fd, (long)buffer, sizeof(buffer), 0, 0, 0);
        if (got <= 0) {
            break;
        }
        write_bytes(STDOUT_FILENO, buffer, (size_t)got);
    }
    kclose(fd);
    say("\n");
}

static void show_disk_tools(void) {
    say("\nDisk tools\n");
    say("----------\n");
    list_disks();
    say("\nKernel partition table:\n");
    show_file("", "/proc/partitions");
    say("Guided install partitions the whole selected disk into ESP + root and extracts selected packages.\n");
}

static void show_network_tools(void) {
    int fd = kopen("/sys/class/net", O_RDONLY | O_DIRECTORY);
    say("\nNetwork tools\n");
    say("-------------\n");
    say("installed default: systemd-networkd DHCP on wired interfaces (en* eth*)\n");
    say("install-time modes: dhcp, static IPv4, or off\n");
    if (fd < 0) {
        say("Cannot read /sys/class/net.\n");
        return;
    }

    char buf[4096];
    int count = 0;
    for (;;) {
        long got = ksys(SYS_getdents64, fd, (long)buf, sizeof(buf), 0, 0, 0);
        if (got <= 0) {
            break;
        }
        long pos = 0;
        while (pos < got) {
            struct linux_dirent64 *entry = (struct linux_dirent64 *)(buf + pos);
            const char *name = entry->d_name;
            if (name[0] != '.') {
                char state_path[256];
                char mac_path[256];
                char carrier_path[256];
                char state[64];
                char mac[64];
                char carrier[16];
                path3(state_path, sizeof(state_path), "/sys/class/net/", name, "/operstate");
                path3(mac_path, sizeof(mac_path), "/sys/class/net/", name, "/address");
                path3(carrier_path, sizeof(carrier_path), "/sys/class/net/", name, "/carrier");
                if (!read_text_file(state_path, state, sizeof(state))) {
                    copy_string(state, sizeof(state), "unknown");
                }
                if (!read_text_file(mac_path, mac, sizeof(mac))) {
                    copy_string(mac, sizeof(mac), "unknown");
                }
                if (!read_text_file(carrier_path, carrier, sizeof(carrier))) {
                    copy_string(carrier, sizeof(carrier), "n/a");
                }
                say("  ");
                say(name);
                say("  state=");
                say(state);
                say("  carrier=");
                say(carrier);
                say("  mac=");
                say(mac);
                say("\n");
                count++;
            }
            pos += entry->d_reclen;
        }
    }
    kclose(fd);
    if (!count) {
        say("  no network interfaces found\n");
    }
    say("\nThe installer writes a systemd-networkd profile into the target rootfs.\n");
}

static char package_index_buffer[4 * 1024 * 1024];
#define MAX_SELECTED_PACKAGES 512
#define PACKAGE_NAME_LEN 64
static char selected_packages[MAX_SELECTED_PACKAGES][PACKAGE_NAME_LEN];
static int selected_package_count = 0;
static char selected_package_profile[PACKAGE_NAME_LEN] = "minimal-systemd";
static char selected_container_runtime[32] = "none";
static char selected_locale[64] = "ko_KR.UTF-8";
static char selected_keymap[32] = "kr";
static char selected_timezone[64] = "Asia/Seoul";
static char selected_ai_mode[16] = "off";
static char selected_ai_endpoint[256] = "http://127.0.0.1:8080/v1/chat/completions";
static char selected_ai_model[64] = "kiki-ops";

static int read_small_file_raw(const char *path, char *buffer, size_t size, long *out_len) {
    if (size == 0) {
        return 0;
    }
    int fd = kopen(path, O_RDONLY);
    if (fd < 0) {
        buffer[0] = 0;
        return 0;
    }
    long got = ksys(SYS_read, fd, (long)buffer, (long)(size - 1), 0, 0, 0);
    kclose(fd);
    if (got <= 0) {
        buffer[0] = 0;
        return 0;
    }
    buffer[got] = 0;
    if (out_len) {
        *out_len = got;
    }
    return 1;
}

static void show_package_names_from_index(const char *path) {
    long len = 0;
    if (!read_small_file_raw(path, package_index_buffer, sizeof(package_index_buffer), &len)) {
        say("Cannot read package repository index.\n");
        return;
    }

    char unique[MAX_SELECTED_PACKAGES][PACKAGE_NAME_LEN];
    int records = 0;
    int unique_count = 0;
    int shown = 0;
    for (int i = 0; i < MAX_SELECTED_PACKAGES; i++) {
        unique[i][0] = 0;
    }
    for (long i = 0; i < len; i++) {
        if (!starts_with(package_index_buffer + i, "\"name\"")) {
            continue;
        }
        records++;
        if (shown < 16) {
            char *p = package_index_buffer + i;
            while (*p && *p != ':') {
                p++;
            }
            while (*p && *p != '"') {
                p++;
            }
            if (*p == '"') {
                p++;
            }
            char *value = p;
            while (*p && *p != '"') {
                p++;
            }
            say("  - ");
            write_bytes(STDOUT_FILENO, value, (size_t)(p - value));
            say("\n");
            shown++;
        }
        char value[PACKAGE_NAME_LEN];
        char *p = package_index_buffer + i;
        while (*p && *p != ':') {
            p++;
        }
        while (*p && *p != '"') {
            p++;
        }
        if (*p == '"') {
            p++;
        }
        size_t used = 0;
        while (*p && *p != '"' && used + 1 < sizeof(value)) {
            value[used++] = *p++;
        }
        value[used] = 0;
        int seen = 0;
        for (int j = 0; j < unique_count; j++) {
            if (kstrcmp(unique[j], value) == 0) {
                seen = 1;
                break;
            }
        }
        if (!seen && unique_count < MAX_SELECTED_PACKAGES) {
            copy_string(unique[unique_count], PACKAGE_NAME_LEN, value);
            unique_count++;
        }
    }

    char line[96];
    size_t out = 0;
    out = append_string(line, sizeof(line), out, "package records: ");
    out = append_u64(line, sizeof(line), out, (u64)records);
    out = append_string(line, sizeof(line), out, "\nunique package names: ");
    out = append_u64(line, sizeof(line), out, (u64)unique_count);
    append_string(line, sizeof(line), out, "\n");
    say(line);
    if (records > shown) {
        say("  ...more packages are listed in the repository index.\n");
    }
}

static int json_name_value_at(char *p, char *out, size_t out_size) {
    if (!starts_with(p, "\"name\"")) {
        return 0;
    }
    while (*p && *p != ':') {
        p++;
    }
    if (*p != ':') {
        return 0;
    }
    p++;
    while (*p && *p != '"') {
        p++;
    }
    if (*p != '"') {
        return 0;
    }
    p++;
    size_t used = 0;
    while (*p && *p != '"' && used + 1 < out_size) {
        out[used++] = *p++;
    }
    out[used] = 0;
    return used > 0;
}

static int json_file_value_before_name(char *buffer, long name_offset, char *out, size_t out_size) {
    long start = name_offset > 1024 ? name_offset - 1024 : 0;
    char *best = NULL;
    for (long i = start; i < name_offset; i++) {
        if (starts_with(buffer + i, "\"file\"")) {
            best = buffer + i;
        }
    }
    if (!best) {
        return 0;
    }
    while (*best && *best != ':') {
        best++;
    }
    if (*best != ':') {
        return 0;
    }
    best++;
    while (*best && *best != '"') {
        best++;
    }
    if (*best != '"') {
        return 0;
    }
    best++;
    size_t used = 0;
    while (*best && *best != '"' && used + 1 < out_size) {
        out[used++] = *best++;
    }
    out[used] = 0;
    return used > 0;
}

static int find_package_index_path(char *out, size_t out_size) {
    char root[256];
    if (!find_install_media_root(root, sizeof(root))) {
        return 0;
    }
    path3(out, out_size, root, "/kiki/repo/index.x86_64.json", "");
    return file_exists(out);
}

static int selected_index(const char *name) {
    for (int i = 0; i < selected_package_count; i++) {
        if (kstrcmp(selected_packages[i], name) == 0) {
            return i;
        }
    }
    return -1;
}

static void selected_clear(void) {
    selected_package_count = 0;
    for (int i = 0; i < MAX_SELECTED_PACKAGES; i++) {
        selected_packages[i][0] = 0;
    }
}

static void selected_set_profile(const char *profile) {
    copy_string(selected_package_profile, sizeof(selected_package_profile), profile && profile[0] ? profile : "custom");
}

static void selected_set_runtime(const char *runtime) {
    copy_string(selected_container_runtime, sizeof(selected_container_runtime), runtime && runtime[0] ? runtime : "none");
}

static int selected_profile_is_kubernetes(void) {
    return starts_with(selected_package_profile, "kiki-kube-");
}

static int selected_profile_is_kube_compute(void) {
    return kstrcmp(selected_package_profile, "kiki-kube-compute") == 0 ||
           kstrcmp(selected_package_profile, "kiki-kube-compute-containerd") == 0 ||
           kstrcmp(selected_package_profile, "kiki-kube-node") == 0;
}

static int selected_runtime_is_containerd(void) {
    return kstrcmp(selected_container_runtime, "containerd") == 0;
}

static const char *selected_kubernetes_role(void) {
    if (!selected_profile_is_kubernetes()) {
        return "none";
    }
    if (starts_with(selected_package_profile, "kiki-kube-bootstrap")) {
        return "bootstrap-control-plane";
    }
    if (starts_with(selected_package_profile, "kiki-kube-control") ||
        kstrcmp(selected_package_profile, "kiki-kube-controller") == 0) {
        return "control-plane";
    }
    return "compute";
}

static const char *selected_kubeadm_action(void) {
    if (!selected_profile_is_kubernetes()) {
        return "";
    }
    return kstrcmp(selected_kubernetes_role(), "bootstrap-control-plane") == 0 ? "init" : "join";
}

static const char *selected_kubeadm_template(void) {
    const char *role = selected_kubernetes_role();
    if (kstrcmp(role, "bootstrap-control-plane") == 0) {
        return "/etc/kubernetes/kiki/kubeadm-init.yaml";
    }
    if (kstrcmp(role, "control-plane") == 0) {
        return "/etc/kubernetes/kiki/kubeadm-join-control-plane.yaml";
    }
    if (kstrcmp(role, "compute") == 0) {
        return "/etc/kubernetes/kiki/kubeadm-join-compute.yaml";
    }
    return "";
}

static const char *selected_kubeadm_command(void) {
    if (!selected_profile_is_kubernetes()) {
        return "";
    }
    return kstrcmp(selected_kubeadm_action(), "init") == 0 ?
        "kubeadm init --config /etc/kubernetes/kiki/kubeadm.local.yaml" :
        "kubeadm join --config /etc/kubernetes/kiki/kubeadm.local.yaml";
}

static const char *selected_kubeadm_cri_socket(void) {
    if (!selected_profile_is_kubernetes()) {
        return "";
    }
    return selected_runtime_is_containerd() ?
        "unix:///run/containerd/containerd.sock" :
        "unix:///var/run/crio/crio.sock";
}

static int selected_kubernetes_control_plane(void) {
    const char *role = selected_kubernetes_role();
    return kstrcmp(role, "bootstrap-control-plane") == 0 || kstrcmp(role, "control-plane") == 0;
}

static int selected_add(const char *name) {
    if (!name || !name[0]) {
        return 0;
    }
    if (selected_index(name) >= 0) {
        return 0;
    }
    if (selected_package_count >= MAX_SELECTED_PACKAGES) {
        say("Selected package list is full.\n");
        return 0;
    }
    copy_string(selected_packages[selected_package_count], PACKAGE_NAME_LEN, name);
    selected_package_count++;
    return 1;
}

static int selected_remove(const char *name) {
    int removed = 0;
    for (int i = 0; i < selected_package_count; i++) {
        if (kstrcmp(selected_packages[i], name) != 0) {
            continue;
        }
        for (int j = i; j + 1 < selected_package_count; j++) {
            copy_string(selected_packages[j], PACKAGE_NAME_LEN, selected_packages[j + 1]);
        }
        selected_package_count--;
        selected_packages[selected_package_count][0] = 0;
        i--;
        removed++;
    }
    return removed;
}

static void apply_ai_to_selected_packages(void) {
    if (kstrcmp(selected_ai_mode, "off") == 0) {
        selected_remove("kiki-ai-console");
        selected_remove("kiki-kmscon");
        selected_remove("llama-cpp");
        return;
    }
    selected_add("kiki-ai-console");
    selected_add("kiki-kmscon");
    if (kstrcmp(selected_ai_mode, "local") == 0) {
        selected_add("llama-cpp");
    } else {
        selected_remove("llama-cpp");
    }
}

static void show_selected_packages(void) {
    char line[128];
    if (selected_package_count == 0) {
        say("  no packages selected\n");
        return;
    }
    for (int i = 0; i < selected_package_count; i++) {
        size_t out = 0;
        out = append_string(line, sizeof(line), out, "  ");
        out = append_u64(line, sizeof(line), out, (u64)(i + 1));
        out = append_string(line, sizeof(line), out, ") ");
        out = append_string(line, sizeof(line), out, selected_packages[i]);
        append_string(line, sizeof(line), out, "\n");
        say(line);
    }
}

static int package_exists_in_index(const char *index_path, const char *name) {
    long len = 0;
    if (!read_small_file_raw(index_path, package_index_buffer, sizeof(package_index_buffer), &len)) {
        return 0;
    }
    for (long i = 0; i < len; i++) {
        char value[PACKAGE_NAME_LEN];
        if (json_name_value_at(package_index_buffer + i, value, sizeof(value)) && kstrcmp(value, name) == 0) {
            return 1;
        }
    }
    return 0;
}

static int find_package_file_for_name(const char *index_path, const char *media_root, const char *name, char *out, size_t out_size) {
    long len = 0;
    char filename[128];
    char selected[128];
    selected[0] = 0;
    if (!read_small_file_raw(index_path, package_index_buffer, sizeof(package_index_buffer), &len)) {
        return 0;
    }
    for (long i = 0; i < len; i++) {
        char value[PACKAGE_NAME_LEN];
        if (json_name_value_at(package_index_buffer + i, value, sizeof(value)) && kstrcmp(value, name) == 0) {
            if (json_file_value_before_name(package_index_buffer, i, filename, sizeof(filename))) {
                copy_string(selected, sizeof(selected), filename);
            }
        }
    }
    if (!selected[0]) {
        return 0;
    }
    path3(out, out_size, media_root, "/kiki/packages/x86_64/", selected);
    return file_exists(out);
}

static int select_all_packages_from_index(const char *index_path) {
    long len = 0;
    int added = 0;
    if (!read_small_file_raw(index_path, package_index_buffer, sizeof(package_index_buffer), &len)) {
        say("Cannot read package repository index.\n");
        return 0;
    }
    for (long i = 0; i < len; i++) {
        char value[PACKAGE_NAME_LEN];
        if (json_name_value_at(package_index_buffer + i, value, sizeof(value))) {
            if (selected_add(value)) {
                added++;
            }
        }
    }
    return added;
}

static int select_package_set(const char *index_path, const char *profile, const char *label, const char *const packages[]) {
    int added = 0;
    selected_set_profile(profile);
    for (int i = 0; packages[i]; i++) {
        if (!index_path[0] || package_exists_in_index(index_path, packages[i])) {
            if (selected_add(packages[i])) {
                added++;
            }
        }
    }
    apply_ai_to_selected_packages();
    char line[128];
    size_t out = 0;
    out = append_string(line, sizeof(line), out, label);
    out = append_string(line, sizeof(line), out, " selected: ");
    out = append_u64(line, sizeof(line), out, (u64)selected_package_count);
    append_string(line, sizeof(line), out, " packages\n");
    say(line);
    if (added == 0) {
        say("No new packages were added.\n");
    }
    return added;
}

/* KIKI_SHARED_PACKAGE_CATALOG */
static void select_minimal_systemd_packages(const char *index_path) {
    selected_set_runtime("none");
    select_package_set(index_path, "minimal-systemd", "minimal-systemd package set", catalog_minimal);
}

static void select_server_core_packages(const char *index_path) {
    select_minimal_systemd_packages(index_path);
    select_package_set(index_path, "server-core", "server-core general server package set", catalog_server);
}

static void select_kube_profile_packages(const char *index_path, const char *profile, const char *label) {
    if (kstrcmp(selected_container_runtime, "none") == 0) {
        selected_set_runtime("cri-o");
    }
    select_package_set(index_path, profile, label, catalog_minimal);
    select_package_set(index_path, profile, label, catalog_kubernetes_node);
    if (selected_runtime_is_containerd()) {
        select_package_set(index_path, profile, "containerd runtime package set", catalog_container_containerd);
        selected_add("kube-node-config-containerd");
        say("runtime selected: containerd, cgroup driver systemd, swap off for Kubernetes.\n");
    } else {
        selected_set_runtime("cri-o");
        select_package_set(index_path, profile, "CRI-O runtime package set", catalog_container_crio);
        say("runtime selected: CRI-O, cgroup driver systemd, swap off for Kubernetes.\n");
    }
}

static void select_kube_bootstrap_packages(const char *index_path) {
    select_kube_profile_packages(index_path, "kiki-kube-bootstrap", "kiki-kube-bootstrap package set (first control-plane bootstrap)");
}

static void select_kube_control_packages(const char *index_path) {
    select_kube_profile_packages(index_path, "kiki-kube-control", "kiki-kube-control package set (additional control-plane node)");
}

static void select_kube_compute_packages(const char *index_path) {
    select_kube_profile_packages(index_path, "kiki-kube-compute", "kiki-kube-compute package set (compute node)");
}

static int select_named_package_profile(const char *index_path, const char *profile, const char *runtime_override) {
    char effective_profile[96];
    int want_containerd = 0;
    int want_crio = 0;
    copy_string(effective_profile, sizeof(effective_profile), profile && profile[0] ? profile : "minimal-systemd");

    if (runtime_override && runtime_override[0]) {
        if (kstrcmp(runtime_override, "containerd") == 0) {
            want_containerd = 1;
        } else if (kstrcmp(runtime_override, "cri-o") == 0 || kstrcmp(runtime_override, "crio") == 0) {
            want_crio = 1;
        } else if (kstrcmp(runtime_override, "none") != 0) {
            say("Invalid kiki.runtime value. Use cri-o, crio, containerd, or none.\n");
            return 0;
        }
    }

    selected_clear();
    if (kstrcmp(effective_profile, "minimal-systemd") == 0) {
        if (want_containerd || want_crio) {
            say("Runtime override ignored for minimal-systemd; Kubernetes profiles own CRI selection.\n");
        }
        select_minimal_systemd_packages(index_path);
        return 1;
    }
    if (kstrcmp(effective_profile, "server-core") == 0) {
        if (want_containerd || want_crio) {
            say("Runtime override ignored for server-core; use server-container for container runtime profiles.\n");
        }
        select_server_core_packages(index_path);
        return 1;
    }

    if (kstrcmp(effective_profile, "desktop-gnome") == 0) {
        select_minimal_systemd_packages(index_path);
        selected_set_profile("desktop-gnome");
        if (!package_exists_in_index(index_path, "kiki-gnome-desktop")) {
            say("GNOME desktop packages are not included on this installation media.\n");
            return 0;
        }
        select_package_set(index_path, "desktop-gnome", "GNOME desktop", catalog_desktop_gnome);
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
        return 1;
    }

    if (kstrcmp(effective_profile, "kiki-kube-controller") == 0) {
        copy_string(effective_profile, sizeof(effective_profile), "kiki-kube-control");
    } else if (kstrcmp(effective_profile, "kiki-kube-node") == 0) {
        copy_string(effective_profile, sizeof(effective_profile), "kiki-kube-compute");
    }

    if (!starts_with(effective_profile, "kiki-kube-")) {
        say("Unknown kiki.profile value. Use minimal-systemd, server-core, or a kiki-kube-* profile.\n");
        return 0;
    }

    if (ends_with(effective_profile, "-containerd")) {
        want_containerd = 1;
    }
    if (want_containerd && !ends_with(effective_profile, "-containerd")) {
        size_t out = kstrlen(effective_profile);
        append_string(effective_profile, sizeof(effective_profile), out, "-containerd");
    }
    if (want_crio && ends_with(effective_profile, "-containerd")) {
        size_t trim = kstrlen(effective_profile) - kstrlen("-containerd");
        effective_profile[trim] = 0;
    }

    if (ends_with(effective_profile, "-containerd")) {
        selected_set_runtime("containerd");
    } else {
        selected_set_runtime("cri-o");
    }

    if (starts_with(effective_profile, "kiki-kube-bootstrap")) {
        select_kube_profile_packages(index_path, effective_profile, "kiki-kube-bootstrap autoinstall package set");
        return 1;
    }
    if (starts_with(effective_profile, "kiki-kube-control")) {
        select_kube_profile_packages(index_path, effective_profile, "kiki-kube-control autoinstall package set");
        return 1;
    }
    if (starts_with(effective_profile, "kiki-kube-compute")) {
        select_kube_profile_packages(index_path, effective_profile, "kiki-kube-compute autoinstall package set");
        return 1;
    }

    say("Unknown kiki.profile value. Use kiki-kube-bootstrap/control/compute with optional -containerd.\n");
    return 0;
}

static int ensure_selected_profile_packages(const char *index_path) {
    if (!package_exists_in_index(index_path, "tzdata")) {
        say("Required timezone package missing from installer media: tzdata. Rebuild the ISO before installing.\n");
        return 0;
    }
    selected_add("tzdata");
    if (!selected_profile_is_kubernetes()) {
        return 1;
    }
    const char *const common[] = {
        "base-files", "linux", "glibc", "libxcrypt", "zlib", "expat", "openssl",
        "attr", "libcap", "libseccomp", "acl", "ncurses", "util-linux", "cfdisk", "xz", "zstd",
        "kmod", "dbus", "systemd", "bash", "busybox", "coreutils", "findutils",
        "grep", "sed", "gawk", "tar", "gzip", "python", "e2fsprogs", "shadow",
        "sudo", "iproute2", "ca-certificates", "openssh", "curl", "ki2ctl", "kiki-agent", "kiki-netconfig", "kiki-installer-tui",
        "bridge-utils", "ethtool", "nftables", "iptables", "conntrack-tools", "firewalld",
        "cni-plugins", "cri-tools", "socat", "chrony",
        "kubelet", "kubeadm", "kubectl", "kiki-kubeadm",
        NULL,
    };
    const char *const crio_runtime[] = {
        "conmon", "crun", "cri-o", "kube-node-config",
        NULL,
    };
    const char *const containerd_runtime[] = {
        "runc", "containerd", "kube-node-config-containerd",
        NULL,
    };
    const char *const *sets[] = {common, selected_runtime_is_containerd() ? containerd_runtime : crio_runtime, NULL};
    int missing = 0;
    int added = 0;
    char line[160];
    for (int set = 0; sets[set]; set++) {
        const char *const *required = sets[set];
        for (int i = 0; required[i]; i++) {
            if (!package_exists_in_index(index_path, required[i])) {
                size_t out = 0;
                out = append_string(line, sizeof(line), out, "Required Kubernetes package missing from repository index: ");
                out = append_string(line, sizeof(line), out, required[i]);
                append_string(line, sizeof(line), out, "\n");
                say(line);
                missing++;
                continue;
            }
            if (selected_add(required[i])) {
                added++;
            }
        }
    }
    if (missing) {
        say("Kubernetes profile cannot be installed until all required packages are present on the media.\n");
        return 0;
    }
    if (added) {
        size_t out = 0;
        out = append_string(line, sizeof(line), out, "Added missing Kubernetes profile packages before install: ");
        out = append_u64(line, sizeof(line), out, (u64)added);
        append_string(line, sizeof(line), out, "\n");
        say(line);
    }
    return 1;
}

static int check_ai_packages(const char *index_path, const char *mode) {
    if (kstrcmp(mode, "off") == 0) {
        return 1;
    }
    const char *const local_packages[] = {"kiki-ai-console", "kiki-kmscon", "llama-cpp", NULL};
    const char *const remote_packages[] = {"kiki-ai-console", "kiki-kmscon", NULL};
    const char *const *required = kstrcmp(mode, "local") == 0 ? local_packages : remote_packages;
    for (int i = 0; required[i]; i++) {
        if (!package_exists_in_index(index_path, required[i])) {
            say("Required AI package missing from repository index: ");
            say(required[i]);
            say("\n");
            return 0;
        }
    }
    return 1;
}

static int ensure_selected_ai_packages(const char *index_path) {
    if (!check_ai_packages(index_path, selected_ai_mode)) return 0;
    apply_ai_to_selected_packages();
    return 1;
}

static void apply_runtime_to_selected_packages(const char *runtime) {
    if (!selected_profile_is_kubernetes()) {
        selected_set_runtime("none");
        return;
    }
    selected_set_runtime(runtime);
    selected_remove("conmon");
    selected_remove("crun");
    selected_remove("cri-o");
    selected_remove("kube-node-config");
    selected_remove("runc");
    selected_remove("containerd");
    selected_remove("kube-node-config-containerd");
    if (selected_runtime_is_containerd()) {
        selected_add("runc");
        selected_add("containerd");
        selected_add("kube-node-config-containerd");
    } else {
        selected_set_runtime("cri-o");
        selected_add("conmon");
        selected_add("crun");
        selected_add("cri-o");
        selected_add("kube-node-config");
    }
}

static void show_runtime_status(void);
static void show_package_media(void);

static void runtime_menu(void) {
    char choice[16];
    tui_header("Runtime");
    show_runtime_status();
    if (!selected_profile_is_kubernetes()) {
        say("Select a Kubernetes profile before choosing CRI runtime.\n");
        tui_wait();
        return;
    }
    say("\nRuntime actions\n");
    say("---------------\n");
    say("1) Use CRI-O\n");
    say("2) Use containerd\n");
    say("3) Back to installer\n");
    say("\nSelect [3]: ");
    if (read_line(choice, sizeof(choice)) != 0) {
        return;
    }
    if (kstrcmp(choice, "1") == 0) {
        apply_runtime_to_selected_packages("cri-o");
        say("Runtime set to CRI-O.\n");
    } else if (kstrcmp(choice, "2") == 0) {
        apply_runtime_to_selected_packages("containerd");
        say("Runtime set to containerd.\n");
    }
    tui_wait();
}

static void localization_menu(void) {
    char value[96];
    tui_header("Language / keyboard / timezone");
    say("Locale [");
    say(selected_locale);
    say("]: ");
    if (read_line(value, sizeof(value)) == 0 && value[0]) {
        copy_string(selected_locale, sizeof(selected_locale), value);
    }
    say("Keyboard map [");
    say(selected_keymap);
    say("]: ");
    if (read_line(value, sizeof(value)) == 0 && value[0]) {
        copy_string(selected_keymap, sizeof(selected_keymap), value);
    }
    say("Timezone [");
    say(selected_timezone);
    say("]: ");
    if (read_line(value, sizeof(value)) == 0 && value[0]) {
        if (value[0] == '/' || contains(value, "..")) {
            say("Timezone must be a relative IANA name such as Asia/Seoul.\n");
        } else {
            copy_string(selected_timezone, sizeof(selected_timezone), value);
        }
    }
    say("Localization settings saved for this installer session.\n");
    tui_wait();
}

static void source_trust_menu(void) {
    char choice[16];
    tui_header("Package source / trust");
    show_package_media();
    if (file_exists(NETINSTALL_CONFIG)) {
        say("\n1) Offline ISO\n2) Official online KI2 repository\nSelect [keep current]: ");
        if (read_line(choice, sizeof(choice)) == 0) {
            if (kstrcmp(choice, "1") == 0 && cli_netinstall) {
                cli_netinstall = 0;
                selected_clear();
            }
            else if (kstrcmp(choice, "2") == 0) cli_netinstall = 1;
        }
        say(cli_netinstall ? "Source: official online repository.\n" : "Source: offline ISO.\n");
    } else {
        say("\nThis medium installs from the attached, verified local repository.\n");
    }
    tui_wait();
}

static void ai_menu(void) {
    char choice[16];
    char endpoint[256];
    tui_header("AI management console");
    say("1) Local CPU llama.cpp model (tty1 AI, tty2 recovery shell)\n");
    say("2) Remote OpenAI-compatible endpoint (tty1 AI, tty2 recovery shell)\n");
    say("3) Disable AI console (tty1 and tty2 login shells)\n");
    say("\nSelect [3]: ");
    if (read_line(choice, sizeof(choice)) != 0) {
        return;
    }
    if (!choice[0]) copy_string(choice, sizeof(choice), "3");
    if (!kstrcmp(choice, "1") || !kstrcmp(choice, "2")) {
        char index[384] = {0};
        if (!find_package_index_path(index, sizeof(index)) ||
            !check_ai_packages(index, !kstrcmp(choice, "1") ? "local" : "remote")) {
            say("AI unavailable on this media. Keeping previous selection.\n");
            tui_wait();
            return;
        }
    }
    if (kstrcmp(choice, "1") == 0) {
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "local");
        copy_string(selected_ai_endpoint, sizeof(selected_ai_endpoint), "http://127.0.0.1:8080/v1/chat/completions");
        copy_string(selected_ai_model, sizeof(selected_ai_model), "kiki-ops");
    } else if (kstrcmp(choice, "2") == 0) {
        say("Endpoint (http:// or https://): ");
        if (read_line(endpoint, sizeof(endpoint)) != 0 || contains(endpoint, "\"") || contains(endpoint, "\\") ||
            !(starts_with(endpoint, "http://") || starts_with(endpoint, "https://"))) {
            say("A valid HTTP(S) endpoint is required.\n");
            tui_wait();
            return;
        }
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "remote");
        copy_string(selected_ai_endpoint, sizeof(selected_ai_endpoint), endpoint);
        copy_string(selected_ai_model, sizeof(selected_ai_model), "kiki-ops");
    } else if (kstrcmp(choice, "3") == 0) {
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
        selected_ai_endpoint[0] = 0;
        selected_ai_model[0] = 0;
    } else {
        say("Unknown selection.\n");
        tui_wait();
        return;
    }
    apply_ai_to_selected_packages();
    say("AI mode set to: ");
    say(selected_ai_mode);
    say("\nCommands always require explicit operator approval before execution.\n");
    tui_wait();
}

static void show_package_media(void);

static void package_selection_menu(void) {
    char choice[32];
    char name[PACKAGE_NAME_LEN];
    char index_path[384];
    index_path[0] = 0;
    if (!find_package_index_path(index_path, sizeof(index_path))) {
        say("Cannot find ki2 repository index on installer media.\n");
        return;
    }

    for (;;) {
        char line[128];
        size_t out = 0;
        say("\nPackage selection\n");
        say("-----------------\n");
        out = append_string(line, sizeof(line), out, "selected packages: ");
        out = append_u64(line, sizeof(line), out, (u64)selected_package_count);
        append_string(line, sizeof(line), out, "\n");
        say(line);
        say("1) Show package repository\n");
        say("2) Select minimal-systemd default package set\n");
        say("3) Select server-core general OS package set\n");
        say("4) Select kiki-kube-bootstrap package set\n");
        say("5) Select kiki-kube-control package set\n");
        say("6) Select kiki-kube-compute package set\n");
        say("7) Select every package on media\n");
        say("8) Add one package by name\n");
        say("9) Clear selected packages\n");
        say("10) Show selected packages\n");
        say("11) Save package selection and return\n");
        if (package_exists_in_index(index_path, "kiki-gnome-desktop"))
            say("12) Select GNOME desktop (offline)\n");
        say("\nSelect: ");
        if (read_line(choice, sizeof(choice)) != 0) {
            continue;
        }
        if (kstrcmp(choice, "1") == 0) {
            show_package_media();
        } else if (kstrcmp(choice, "12") == 0) {
            if (!package_exists_in_index(index_path, "kiki-gnome-desktop")) {
                say("GNOME desktop is not available on this media.\n");
                continue;
            }
            selected_clear();
            if (!select_named_package_profile(index_path, "desktop-gnome", "none")) return;
            apply_ai_to_selected_packages();
            say("GNOME desktop selected. Choose 11 to save.\n");
        } else if (kstrcmp(choice, "2") == 0) {
            selected_clear();
            select_minimal_systemd_packages(index_path);
        } else if (kstrcmp(choice, "3") == 0) {
            selected_clear();
            select_server_core_packages(index_path);
        } else if (kstrcmp(choice, "4") == 0) {
            selected_clear();
            select_kube_bootstrap_packages(index_path);
        } else if (kstrcmp(choice, "5") == 0) {
            selected_clear();
            select_kube_control_packages(index_path);
        } else if (kstrcmp(choice, "6") == 0) {
            selected_clear();
            select_kube_compute_packages(index_path);
        } else if (kstrcmp(choice, "7") == 0) {
            selected_clear();
            selected_set_profile("world");
            selected_set_runtime("none");
            int added = select_all_packages_from_index(index_path);
            apply_ai_to_selected_packages();
            out = 0;
            out = append_string(line, sizeof(line), out, "selected unique packages from media: ");
            out = append_u64(line, sizeof(line), out, (u64)added);
            append_string(line, sizeof(line), out, "\n");
            say(line);
        } else if (kstrcmp(choice, "8") == 0) {
            say("Package name: ");
            if (read_line(name, sizeof(name)) != 0 || !name[0]) {
                say("No package name entered.\n");
            } else if (!package_exists_in_index(index_path, name)) {
                say("Package not found in repository index.\n");
            } else if (selected_add(name)) {
                selected_set_profile("custom");
                selected_set_runtime("none");
                say("Package selected.\n");
            } else {
                say("Package is already selected or selection is full.\n");
            }
        } else if (kstrcmp(choice, "9") == 0) {
            selected_clear();
            selected_set_profile("custom");
            selected_set_runtime("none");
            say("Package selection cleared.\n");
        } else if (kstrcmp(choice, "10") == 0) {
            show_selected_packages();
        } else if (kstrcmp(choice, "11") == 0) {
            say("Package selection saved for this installer session.\n");
            return;
        } else {
            say("Unknown selection.\n");
        }
    }
}

static void show_package_media(void) {
    char root[256];
    char path[384];
    say("\nBOS/ki2 package media\n");
    say("---------------------\n");
    if (!find_install_media_root(root, sizeof(root))) {
        say("Cannot find installer media. Attach the ISO or use an installed image with media mounted.\n");
        return;
    }
    say("media root: ");
    say(root);
    say("\n");

    path3(path, sizeof(path), root, "/manifest.json", "");
    if (file_exists(path)) {
        say("media manifest: present\n");
    } else {
        say("media manifest: missing\n");
    }

    path3(path, sizeof(path), root, "/kiki/rootfs.tar.gz", "");
    say(file_exists(path) ? "rootfs payload: present\n" : "rootfs payload: missing\n");

    path3(path, sizeof(path), root, "/install/kiki-stage1.img", "");
    say(file_exists(path) ? "stage-1 disk image: present\n" : "stage-1 disk image: missing\n");

    path3(path, sizeof(path), root, "/kiki/repo/index.x86_64.json", "");
    if (file_exists(path)) {
        say("repository index: ");
        say(path);
        say("\n");
        show_package_names_from_index(path);
    } else {
        say("repository index: missing\n");
    }

    path3(path, sizeof(path), root, "/kiki/packages/x86_64", "");
    say(file_exists(path) ? "package payload directory: present\n" : "package payload directory: missing\n");
    say("\nUse the package selection menu to choose the install package set.\n");
}

static void prompt_help(void) {
    say("commands:\n");
    say("  help      show this help\n");
    say("  status    show kernel/init status\n");
    say("  services  show basic service status\n");
    say("  packages  inspect BOS/ki2 package media\n");
    say("  plan      show installed declarative install plan\n");
    say("  network   list network interfaces\n");
    say("  disk      show disk and partition inventory\n");
    say("  lsblk     list visible VM disks\n");
    say("  mounts    show /proc/mounts\n");
    say("  cmdline   show kernel command line\n");
    say("  os        show /etc/os-release\n");
    say("  uptime    show /proc/uptime\n");
    say("  clear     redraw the KIKI banner\n");
    say("  reboot    reboot the VM\n");
    say("  poweroff  power off the VM\n");
    say("\n");
}

static int run_busybox_tar_extract(const char *package_path, const char *target_dir) {
    char *argv[] = {
        "/bin/busybox",
        "tar",
        "-xzf",
        (char *)package_path,
        "-C",
        (char *)target_dir,
        "--strip-components=1",
        "--numeric-owner",
        NULL,
    };
    return run_program("/bin/busybox", argv);
}

static int prepare_install_packages(const char *media_root, const char *online_profile, const char *interface,
                                    const char *mode, const char *address, const char *gateway, const char *dns) {
    char names[MAX_SELECTED_PACKAGES * PACKAGE_NAME_LEN + 1];
    size_t out = 0;
    for (int i = 0; i < selected_package_count; i++) {
        out = append_string(names, sizeof(names), out, selected_packages[i]);
        out = append_string(names, sizeof(names), out, "\n");
    }
    mkdir_p("/run/kiki", 0755);
    if (!write_text_file_mode("/run/kiki/selected-packages", names, 0600)) return 0;
    remove_file("/run/kiki/resolved-packages");
    remove_file("/run/kiki/verified-origin");
    char *local_argv[] = {
        "/usr/bin/python3", "-B", "/usr/lib/kiki-installer/ki2media.py",
        "--media-root", (char *)media_root,
        "--public-key", "/etc/ki2/trust/installer-repo.ed25519.pub",
        "--selection-file", "/run/kiki/selected-packages",
        "--resolved-file", "/run/kiki/resolved-packages",
        "--origin-descriptor", "/etc/kiki/installer-origin.json",
        "--provenance-file", "/run/kiki/verified-origin", NULL,
    };
    char *online_argv[] = {
        "/usr/bin/python3", "-B", "/usr/lib/kiki-installer/ki2netinstall.py",
        "--boot-media", (char *)media_root, "--profile", (char *)online_profile,
        "--interface", (char *)interface, "--mode", (char *)mode, "--address", (char *)address,
        "--gateway", (char *)gateway, "--dns", (char *)dns, NULL,
    };
    char **argv = online_profile ? online_argv : local_argv;
    remove_file("/run/kiki/netinstall-error");
    say(online_profile ? "Connecting to the official KI2 repository and verifying packages before disk changes...\n" :
                         "Verifying repository signature, index and all package payloads before disk changes...\n");
    if (run_program("/usr/bin/python3", argv) != 0) {
        say("Media verification failed. Disk changes were not started.\n");
        char detail[512];
        long detail_len = 0;
        const char *message = online_profile ? "공식 저장소 연결과 패키지 검증 로그를 확인하세요." :
            "설치 매체의 서명, 인덱스 또는 패키지를 검증할 수 없습니다. 매체의 SHA-256을 확인하세요.";
        if (online_profile && read_small_file_raw("/run/kiki/netinstall-error", detail, sizeof(detail), &detail_len) && detail_len > 0)
            message = detail;
        if (online_profile) remove_file(GUI_INSTALL_REQUEST_PATH);
        write_gui_install_progress("failed", gui_install_last_percent,
                                   online_profile ? "온라인 설치 준비 실패" : "패키지 준비 실패 · 디스크 변경 전", message);
        return 0;
    }
    long len = 0;
    if (!read_small_file_raw("/run/kiki/resolved-packages", names, sizeof(names), &len)) return 0;
    if (len < 1 || names[len - 1] != '\n') return 0;
    selected_clear();
    long start = 0;
    for (long i = 0; i < len; i++) {
        if (names[i] != '\n') continue;
        names[i] = 0;
        if (i == start || i - start >= PACKAGE_NAME_LEN || !selected_add(names + start)) return 0;
        start = i + 1;
    }
    if (!selected_package_count) return 0;
    return 1;
}

static int verify_install_media(const char *media_root) {
    return prepare_install_packages(media_root, NULL, NULL, NULL, NULL, NULL, NULL);
}

static int format_esp_partition(const char *esp_part) {
    char *argv[] = {
        "/bin/busybox",
        "mkfs.vfat",
        "-F",
        "32",
        "-n",
        "KIKI_EFI",
        (char *)esp_part,
        NULL,
    };
    say("Formatting EFI system partition as FAT32...\n");
    return run_program("/bin/busybox", argv) == 0;
}

static int format_root_partition(const char *root_part) {
    char *argv[] = {
        "/usr/sbin/mke2fs",
        "-F",
        "-t",
        "ext4",
        "-L",
        "KIKI_ROOT",
        (char *)root_part,
        NULL,
    };
    say("Formatting root partition as ext4...\n");
    return run_program("/usr/sbin/mke2fs", argv) == 0;
}

static int format_swap_partition(const char *swap_part) {
    char *argv[] = {
        "/bin/busybox",
        "mkswap",
        "-L",
        "KIKI_SWAP",
        (char *)swap_part,
        NULL,
    };
    say("Formatting swap partition...\n");
    return run_program("/bin/busybox", argv) == 0;
}

static int install_selected_packages_to_target(const char *media_root, const char *index_path, const char *target_root, int online) {
    char package_path[512];
    char line[192];
    int installed = 0;
    mkdir_p("/mnt/target/var/lib/ki2", 0755);
    if (selected_package_count == 0) {
        select_minimal_systemd_packages(index_path);
    }
    if (!ensure_selected_profile_packages(index_path)) {
        return 0;
    }
    for (int i = 0; i < selected_package_count; i++) {
        size_t out = 0;
        if (gui_install_active)
            write_gui_package_progress(i, selected_package_count, selected_packages[i], 0);
        if (!find_package_file_for_name(index_path, media_root, selected_packages[i], package_path, sizeof(package_path))) {
            out = append_string(line, sizeof(line), out, "Package payload missing: ");
            out = append_string(line, sizeof(line), out, selected_packages[i]);
            append_string(line, sizeof(line), out, "\n");
            say(line);
            return 0;
        }
        out = 0;
        out = append_string(line, sizeof(line), out, "Installing package ");
        out = append_u64(line, sizeof(line), out, (u64)(i + 1));
        out = append_string(line, sizeof(line), out, "/");
        out = append_u64(line, sizeof(line), out, (u64)selected_package_count);
        out = append_string(line, sizeof(line), out, ": ");
        out = append_string(line, sizeof(line), out, selected_packages[i]);
        append_string(line, sizeof(line), out, "\n");
        say(line);
        if (run_busybox_tar_extract(package_path, target_root) != 0) {
            say("Package extraction failed.\n");
            return 0;
        }
        installed++;
        if (gui_install_active)
            write_gui_package_progress(installed, selected_package_count, selected_packages[i], 1);
    }

    char list_path[256];
    path3(list_path, sizeof(list_path), target_root, "/var/lib/ki2/installed.list", "");
    int fd = kopen_mode(list_path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd >= 0) {
        for (int i = 0; i < selected_package_count; i++) {
            write_all(fd, selected_packages[i]);
            write_all(fd, "\n");
        }
        ksys(SYS_fsync, fd, 0, 0, 0, 0, 0);
        kclose(fd);
    }

    char repo_copy[256];
    path3(repo_copy, sizeof(repo_copy), target_root, "/var/lib/ki2/repo-index.x86_64.json", "");
    copy_file(index_path, repo_copy);

    /* Keep installed.json in sync with the exact signed archives, so ki2ctl
       can upgrade/remove packages and retain file ownership after installation. */
    char *record_argv[] = {"/usr/bin/python3", "/usr/lib/kiki-installer/ki2media.py",
        "--media-root", (char *)media_root,
        "--public-key", online ? NETINSTALL_KEY : "/etc/ki2/trust/installer-repo.ed25519.pub",
        "--selection-file", list_path, "--record-installed-root", (char *)target_root,
        online ? "--staged" : NULL, NULL};
    if (run_program("/usr/bin/python3", record_argv) != 0) {
        say("Failed to record installed package versions and ownership.\n");
        return 0;
    }

    size_t out = 0;
    out = append_string(line, sizeof(line), out, "Installed package count: ");
    out = append_u64(line, sizeof(line), out, (u64)installed);
    append_string(line, sizeof(line), out, "\n");
    say(line);
    return 1;
}

static int write_installed_boot_config(const char *esp_root, const char *root_part) {
    char cfg_path[256];
    char cfg[4096];
    size_t out = 0;
    path3(cfg_path, sizeof(cfg_path), esp_root, "/boot/grub/kiki-installed.cfg", "");
    mkdir_p("/mnt/esp/boot/grub", 0755);
    mkdir_p("/mnt/esp/boot/grub/fonts", 0755);
    out = append_string(cfg, sizeof(cfg), out, "insmod all_video\n");
    out = append_string(cfg, sizeof(cfg), out, "insmod font\n");
    out = append_string(cfg, sizeof(cfg), out, "insmod gfxterm\n");
    out = append_string(cfg, sizeof(cfg), out, "if loadfont /boot/grub/fonts/unicode.pf2; then\n");
    out = append_string(cfg, sizeof(cfg), out, "    terminal_output gfxterm\n");
    out = append_string(cfg, sizeof(cfg), out, "else\n");
    out = append_string(cfg, sizeof(cfg), out, "    terminal_output console\n");
    out = append_string(cfg, sizeof(cfg), out, "fi\n");
    out = append_string(cfg, sizeof(cfg), out, "terminal_input console\n");
    out = append_string(cfg, sizeof(cfg), out, "set gfxmode=1024x768,800x600,auto\n");
    out = append_string(cfg, sizeof(cfg), out, "set gfxpayload=keep\n");
    out = append_string(cfg, sizeof(cfg), out, "set timeout=3\n");
    out = append_string(cfg, sizeof(cfg), out, "set default=0\n");
    out = append_string(cfg, sizeof(cfg), out, "if [ -f /boot/grub/kiki/theme.txt -a -f /boot/grub/kiki/logo.png ]; then\n");
    out = append_string(cfg, sizeof(cfg), out, "    if insmod gfxmenu; then\n");
    out = append_string(cfg, sizeof(cfg), out, "        if insmod png; then\n");
    out = append_string(cfg, sizeof(cfg), out, "            set theme=/boot/grub/kiki/theme.txt\n");
    out = append_string(cfg, sizeof(cfg), out, "            export theme\n");
    out = append_string(cfg, sizeof(cfg), out, "        fi\n    fi\nfi\n");
    out = append_string(cfg, sizeof(cfg), out, "menuentry 'KIKI OS installed (systemd handoff)' {\n");
    out = append_string(cfg, sizeof(cfg), out, "    set gfxpayload=keep\n");
    out = append_string(cfg, sizeof(cfg), out, "    linux /boot/vmlinuz-kiki console=tty0 loglevel=4 root=");
    out = append_string(cfg, sizeof(cfg), out, root_part);
    out = append_string(cfg, sizeof(cfg), out, " rw init=/init kiki.boot=installed\n");
    out = append_string(cfg, sizeof(cfg), out, "    initrd /boot/initramfs-kiki.img\n");
    out = append_string(cfg, sizeof(cfg), out, "}\n");
    out = append_string(cfg, sizeof(cfg), out, "menuentry 'KIKI OS installed (BIOS text fallback)' {\n");
    out = append_string(cfg, sizeof(cfg), out, "    set gfxpayload=text\n");
    out = append_string(cfg, sizeof(cfg), out, "    linux /boot/vmlinuz-kiki console=tty0 quiet loglevel=3 nomodeset vga=normal root=");
    out = append_string(cfg, sizeof(cfg), out, root_part);
    out = append_string(cfg, sizeof(cfg), out, " rw init=/init kiki.boot=installed\n");
    out = append_string(cfg, sizeof(cfg), out, "    initrd /boot/initramfs-kiki.img\n");
    append_string(cfg, sizeof(cfg), out, "}\n");
    return write_text_file(cfg_path, cfg);
}

static int write_target_fstab_and_identity(const char *target_root, const char *esp_part, const char *root_part, const char *swap_part, const char *hostname) {
    char path[256];
    char fstab[768];
    size_t out = 0;
    (void)esp_part;
    (void)root_part;
    mkdir_p("/mnt/target/etc", 0755);
    path3(path, sizeof(path), target_root, "/etc/fstab", "");
    out = append_string(fstab, sizeof(fstab), out, "# KIKI installer generated fstab\n");
    out = append_string(fstab, sizeof(fstab), out, "LABEL=KIKI_ROOT / ext4 defaults 0 1\n");
    out = append_string(fstab, sizeof(fstab), out, "LABEL=KIKI_EFI /boot/efi vfat noauto,nofail,x-systemd.device-timeout=3s,umask=0077 0 0\n");
    if (swap_part && swap_part[0]) {
        out = append_string(fstab, sizeof(fstab), out, "LABEL=KIKI_SWAP none swap defaults,nofail,x-systemd.device-timeout=10s 0 0\n");
    }
    if (!write_text_file(path, fstab)) {
        return 0;
    }
    path3(path, sizeof(path), target_root, "/etc/hostname", "");
    char hostname_file[96];
    out = 0;
    out = append_string(hostname_file, sizeof(hostname_file), out, hostname && hostname[0] ? hostname : "localhost.localdomain");
    append_string(hostname_file, sizeof(hostname_file), out, "\n");
    if (!write_text_file(path, hostname_file)) {
        return 0;
    }
    path3(path, sizeof(path), target_root, "/boot/efi", "");
    mkdir_p(path, 0755);
    return 1;
}

static int write_target_ld_so_config(const char *target_root) {
    char path[256];
    path3(path, sizeof(path), target_root, "/etc/ld.so.conf", "");
    const char *config =
        "/lib\n"
        "/lib64\n"
        "/usr/lib\n"
        "/usr/lib64\n"
        "/usr/lib/systemd\n"
        "include /etc/ld.so.conf.d/*.conf\n";
    return write_text_file(path, config);
}

static int refresh_target_ld_cache(const char *target_root) {
    char ldconfig_path[256];
    path3(ldconfig_path, sizeof(ldconfig_path), target_root, "/sbin/ldconfig", "");
    if (!file_exists(ldconfig_path)) {
        path3(ldconfig_path, sizeof(ldconfig_path), target_root, "/usr/sbin/ldconfig", "");
    }
    if (!file_exists(ldconfig_path)) {
        say("ldconfig not found in target root; installed system may miss shared-library cache.\n");
        return 0;
    }
    char *argv[] = {
        ldconfig_path,
        "-r",
        (char *)target_root,
        NULL,
    };
    say("Refreshing target shared-library cache...\n");
    return run_program(ldconfig_path, argv) == 0;
}

static int refresh_target_gsettings_cache(const char *target_root) {
    char *argv[] = {"/bin/sh", "-c",
        "if [ -d /usr/share/glib-2.0/schemas ]; then exec /usr/bin/glib-compile-schemas --strict /usr/share/glib-2.0/schemas; fi",
        NULL};
    if (run_chroot_program(target_root, "/bin/sh", argv) != 0) {
        say("Target GSettings schema cache generation failed.\n");
        return 0;
    }
    return 1;
}

static void ensure_target_baseline_layout(void) {
    mkdir_p("/mnt/target/tmp", 01777);
    chmod_path("/mnt/target/tmp", 01777);
    mkdir_p("/mnt/target/var", 0755);
    mkdir_p("/mnt/target/var/tmp", 01777);
    chmod_path("/mnt/target/var/tmp", 01777);
    mkdir_p("/mnt/target/run", 0755);
    mkdir_p("/mnt/target/usr/sbin", 0755);
    mkdir_p("/mnt/target/lib64", 0755);
    if (file_exists("/mnt/target/sbin/sulogin") && !file_exists("/mnt/target/usr/sbin/sulogin")) {
        make_symlink("../../sbin/sulogin", "/mnt/target/usr/sbin/sulogin");
    }
    if (file_exists("/mnt/target/usr/lib/libcrypt.so.1.1.0") && !file_exists("/mnt/target/lib64/libcrypt.so.2")) {
        make_symlink("../usr/lib/libcrypt.so.1.1.0", "/mnt/target/lib64/libcrypt.so.2");
    }
    if (file_exists("/mnt/target/usr/lib/libcrypt.so.1.1.0") && !file_exists("/mnt/target/lib64/libcrypt.so.1")) {
        make_symlink("../usr/lib/libcrypt.so.1.1.0", "/mnt/target/lib64/libcrypt.so.1");
    }
    if (file_exists("/mnt/target/lib64/ld-linux-x86-64.so.2")) {
        chmod_path("/mnt/target/lib64/ld-linux-x86-64.so.2", 0755);
    }
    if (file_exists("/mnt/target/lib/ld-linux-x86-64.so.2")) {
        chmod_path("/mnt/target/lib/ld-linux-x86-64.so.2", 0755);
    }
    if (file_exists("/mnt/target/lib/ld-linux.so.2")) {
        chmod_path("/mnt/target/lib/ld-linux.so.2", 0755);
    }
    if (file_exists("/mnt/target/usr/lib64/ld-linux-x86-64.so.2")) {
        chmod_path("/mnt/target/usr/lib64/ld-linux-x86-64.so.2", 0755);
    }
    if (file_exists("/mnt/target/etc/systemd/system/default.target")) {
        chmod_path("/mnt/target/etc/systemd/system/default.target", 0644);
    }
    if (file_exists("/mnt/target/etc/systemd/system/tmp.mount")) {
        chmod_path("/mnt/target/etc/systemd/system/tmp.mount", 0644);
    }
    if (file_exists("/mnt/target/etc/systemd/system/kiki-boot-prepare.service")) {
        chmod_path("/mnt/target/etc/systemd/system/kiki-boot-prepare.service", 0644);
    }
    if (file_exists("/mnt/target/etc/systemd/system/sshd.service")) {
        chmod_path("/mnt/target/etc/systemd/system/sshd.service", 0644);
    }
    if (file_exists("/mnt/target/etc/systemd/system/kiki-agent.service")) {
        chmod_path("/mnt/target/etc/systemd/system/kiki-agent.service", 0644);
    }
}

static int same_unit_link(const char *target, const char *linkpath, const char *actual) {
    char resolved[512];
    unsigned long used = 0, pos = 0;
    if (actual[0] == '/') return kstrcmp(actual, target) == 0;
    /* Normalize a relative link lexically inside the installed system, not the live root. */
    if (!starts_with(linkpath, "/mnt/target/")) return 0;
    linkpath += 11;
    while (linkpath[pos]) {
        if (used + 1 >= sizeof(resolved)) return 0;
        resolved[used++] = linkpath[pos++];
    }
    while (used && resolved[used - 1] != '/') used--;
    pos = 0;
    while (actual[pos]) {
        unsigned long start, length;
        while (actual[pos] == '/') pos++;
        start = pos;
        while (actual[pos] && actual[pos] != '/') pos++;
        length = pos - start;
        if (!length || (length == 1 && actual[start] == '.')) continue;
        if (length == 2 && actual[start] == '.' && actual[start + 1] == '.') {
            if (used <= 1) return 0;
            used--;
            while (used && resolved[used - 1] != '/') used--;
        } else {
            if (used + length + 1 >= sizeof(resolved)) return 0;
            for (unsigned long i = 0; i < length; i++) resolved[used++] = actual[start + i];
            resolved[used++] = '/';
        }
    }
    if (used > 1) used--;
    resolved[used] = 0;
    return kstrcmp(resolved, target) == 0;
}

static int required_unit_symlink(const char *target, const char *linkpath) {
    char actual[512];
    char *check[] = {"/bin/sh", "-c", "test -f \"$1\" && test -s \"$1\" && test -r \"$1\"",
                     "kiki-check-unit", (char *)target, NULL};
    /* Resolve absolute aliases in the installed root, never against the live installer. */
    if (run_chroot_program("/mnt/target", "/bin/sh", check) != 0) {
        say("Required service unit missing, empty or unreadable: ");
        say(target);
        say("\n");
        return 0;
    }
    long result = ksys(SYS_symlink, (long)target, (long)linkpath, 0, 0, 0, 0);
    if (result == 0) return 1;
    if (result == -17) {
        long length = ksys(SYS_readlink, (long)linkpath, (long)actual, sizeof(actual) - 1, 0, 0, 0);
        if (length >= 0 && length < (long)sizeof(actual) - 1) {
            actual[length] = 0;
            if (same_unit_link(target, linkpath, actual)) return 1;
        }
    }
    say("Required service link failed: ");
    say(linkpath);
    say("\n");
    return 0;
}

static int prepare_gnome_target(void) {
    if (selected_index("kiki-gnome-desktop") < 0) return 1;
    if (!file_exists("/mnt/target/usr/lib/systemd/system/gdm.service") ||
        !file_exists("/mnt/target/usr/libexec/kiki-desktop-prepare")) {
        say("GNOME integration files are missing from the installed packages.\n");
        return 0;
    }
    char *argv[] = {"/usr/libexec/kiki-desktop-prepare", NULL};
    int proc_ready = mount_one("proc", "/mnt/target/proc", "proc", 0, "");
    int dev_ready = proc_ready && mount_one("", "/mnt/target/dev", "/dev", 4096, "");
    int sys_ready = dev_ready && mount_one("sysfs", "/mnt/target/sys", "sysfs", 0, "");
    int status = sys_ready ? run_chroot_program("/mnt/target", argv[0], argv) : 1;
    int cleanup_ok = 1;
    if (sys_ready && ksys(SYS_umount2, (long)"/mnt/target/sys", 0, 0, 0, 0, 0) < 0) cleanup_ok = 0;
    if (dev_ready && ksys(SYS_umount2, (long)"/mnt/target/dev", 0, 0, 0, 0, 0) < 0) cleanup_ok = 0;
    if (proc_ready && ksys(SYS_umount2, (long)"/mnt/target/proc", 0, 0, 0, 0, 0) < 0) cleanup_ok = 0;
    if (status != 0 || !cleanup_ok) {
        say("GNOME account/cache preparation failed.\n");
        return 0;
    }
    remove_file("/mnt/target/etc/systemd/system/getty.target.wants/getty@tty1.service");
    remove_file("/mnt/target/etc/systemd/system/getty.target.wants/kiki-ai-console-kmscon@tty1.service");
    remove_file("/mnt/target/etc/systemd/system/getty.target.wants/kiki-ai-console@tty1.service");
    remove_file("/mnt/target/etc/systemd/system/default.target");
    return required_unit_symlink("/usr/lib/systemd/system/graphical.target", "/mnt/target/etc/systemd/system/default.target") &&
           required_unit_symlink("/usr/lib/systemd/system/gdm.service", "/mnt/target/etc/systemd/system/display-manager.service");
}

static int enable_default_systemd_units(void) {
    int ok = 1;
    mkdir_p("/mnt/target/etc/systemd/system/basic.target.wants", 0755);
    mkdir_p("/mnt/target/etc/systemd/system/getty.target.wants", 0755);
    mkdir_p("/mnt/target/etc/systemd/system/multi-user.target.wants", 0755);
    mkdir_p("/mnt/target/etc/systemd/system/network-online.target.wants", 0755);
    mkdir_p("/mnt/target/etc/systemd/system/sockets.target.wants", 0755);
    mkdir_p("/mnt/target/etc/systemd/system/sysinit.target.wants", 0755);
    ok &= required_unit_symlink("/usr/lib/systemd/system/dbus.service", "/mnt/target/etc/systemd/system/basic.target.wants/dbus.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/dbus.socket", "/mnt/target/etc/systemd/system/sockets.target.wants/dbus.socket");
    if (kstrcmp(selected_ai_mode, "off") == 0) {
        ok &= required_unit_symlink("/usr/lib/systemd/system/getty@.service", "/mnt/target/etc/systemd/system/getty.target.wants/getty@tty1.service");
    } else {
        ok &= required_unit_symlink("/etc/systemd/system/kiki-ai-console-kmscon@.service", "/mnt/target/etc/systemd/system/getty.target.wants/kiki-ai-console-kmscon@tty1.service");
        if (kstrcmp(selected_ai_mode, "local") == 0) {
            ok &= required_unit_symlink("/etc/systemd/system/kiki-llama-server.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/kiki-llama-server.service");
        }
    }
    ok &= required_unit_symlink("/usr/lib/systemd/system/getty@.service", "/mnt/target/etc/systemd/system/getty.target.wants/getty@tty2.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-logind.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/systemd-logind.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-networkd.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/systemd-networkd.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-networkd.socket", "/mnt/target/etc/systemd/system/sockets.target.wants/systemd-networkd.socket");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-network-generator.service", "/mnt/target/etc/systemd/system/sysinit.target.wants/systemd-network-generator.service");
    /* Wait for IPv4 only with carrier. Keep networkd active for hotplug. */
    mkdir_p("/mnt/target/etc/systemd/system/systemd-networkd-wait-online.service.d", 0755);
    ok &= write_text_file("/mnt/target/etc/systemd/system/systemd-networkd-wait-online.service.d/30-kiki-carrier.conf",
        "[Service]\nExecCondition=/bin/sh /etc/systemd/network/kiki-check-carrier.sh\n");
    mkdir_p("/mnt/target/etc/systemd/network", 0755);
    ok &= write_text_file("/mnt/target/etc/systemd/network/kiki-check-carrier.sh",
        "for delay in 1 1 1 0; do\n"
        "  for link in /sys/class/net/*; do\n"
        "    case \"$link\" in */lo) continue ;; esac\n"
        "    if read -r carrier 2>/dev/null < \"$link/carrier\" && [ \"$carrier\" = 1 ]; then exit 0; fi\n"
        "  done\n"
        "  if [ \"$delay\" = 1 ]; then sleep 1 || exit 255; fi\n"
        "done\n"
        "exit 1\n");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-networkd-wait-online.service", "/mnt/target/etc/systemd/system/network-online.target.wants/systemd-networkd-wait-online.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-resolved.service", "/mnt/target/etc/systemd/system/sysinit.target.wants/systemd-resolved.service");
    ok &= required_unit_symlink("/etc/systemd/system/kiki-boot-prepare.service", "/mnt/target/etc/systemd/system/sysinit.target.wants/kiki-boot-prepare.service");
    ok &= required_unit_symlink("/etc/systemd/system/sshd.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/sshd.service");
    ok &= required_unit_symlink("/etc/systemd/system/kiki-agent.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/kiki-agent.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/dbus-org.freedesktop.login1.service", "/mnt/target/etc/systemd/system/dbus-org.freedesktop.login1.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-networkd.service", "/mnt/target/etc/systemd/system/dbus-org.freedesktop.network1.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/systemd-resolved.service", "/mnt/target/etc/systemd/system/dbus-org.freedesktop.resolve1.service");
    return ok;
}


static int enable_kubernetes_systemd_units(void) {
    int ok = 1;
    mkdir_p("/mnt/target/etc/systemd/system/multi-user.target.wants", 0755);
    if (!selected_runtime_is_containerd()) {
        ok &= required_unit_symlink("/usr/lib/systemd/system/crio.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/crio.service");
    }
    if (selected_runtime_is_containerd()) {
        ok &= required_unit_symlink("/usr/lib/systemd/system/containerd.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/containerd.service");
    }
    ok &= required_unit_symlink("/usr/lib/systemd/system/kubelet.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/kubelet.service");
    ok &= required_unit_symlink("/usr/lib/systemd/system/chronyd.service", "/mnt/target/etc/systemd/system/multi-user.target.wants/chronyd.service");
    return ok;
}

static int enable_catalog_group_units(void) {
    for (int i = 0; catalog_group_policies[i].id; i++) {
        const CatalogGroup *g = &catalog_group_policies[i];
        /* Core aliases are established above; AI modes have explicit policy. */
        if (kstrcmp(g->id, "minimal") == 0 || starts_with(g->id, "ai-console")) continue;
        int present = g->packages[0] != NULL;
        for (int p = 0; g->packages[p]; p++) {
            if (selected_index(g->packages[p]) < 0) present = 0;
        }
        if (!present) continue;
        for (int n = 0; g->enable[n]; n++) {
            char *argv[] = {"/usr/bin/systemctl", "--no-reload", "enable", (char *)g->enable[n], NULL};
            if (run_chroot_program("/mnt/target", "/usr/bin/systemctl", argv) != 0) {
                say("Cannot enable catalogue service: "); say(g->enable[n]); say("\n");
                return 0;
            }
        }
        for (int n = 0; g->disable[n]; n++) {
            char *argv[] = {"/usr/bin/systemctl", "--no-reload", "disable", (char *)g->disable[n], NULL};
            /* Obsolete units may be absent on a fresh installation. */
            run_chroot_program("/mnt/target", "/usr/bin/systemctl", argv);
        }
    }
    return 1;
}

static int install_target_boot_branding(const char *media_root, const char *esp_root) {
    char theme[512], image[512], background[512], target[512];
    path3(theme, sizeof(theme), media_root, "/boot/grub/kiki/theme.txt", "");
    path3(image, sizeof(image), media_root, "/boot/grub/kiki/logo.png", "");
    path3(background, sizeof(background), media_root, "/boot/grub/kiki/background.png", "");
    int has_theme = file_exists(theme);
    int has_image = file_exists(image);
    /* Older, unbranded media remain bootable. A partial asset set is an error. */
    if (!has_theme && !has_image) return 1;
    if (!has_theme || !has_image) return 0;
    path3(target, sizeof(target), esp_root, "/boot/grub/kiki", "");
    mkdir_p(target, 0755);
    path3(target, sizeof(target), esp_root, "/boot/grub/kiki/logo.png", "");
    if (!copy_file(image, target)) return 0;
    if (file_exists(background)) {
        path3(target, sizeof(target), esp_root, "/boot/grub/kiki/background.png", "");
        if (!copy_file(background, target)) return 0;
    }
    path3(target, sizeof(target), esp_root, "/boot/grub/kiki/theme.txt", "");
    return copy_file(theme, target);
}

static int install_uefi_boot_files(const char *media_root, const char *target_root, const char *esp_root, const char *root_part) {
    char src[512];
    char dst[512];
    mkdir_p("/mnt/esp/EFI/BOOT", 0755);
    mkdir_p("/mnt/esp/boot", 0755);
    mkdir_p("/mnt/esp/boot/grub/fonts", 0755);
    mkdir_p("/mnt/target/boot", 0755);

    path3(src, sizeof(src), media_root, "/kiki/bootloader/EFI/BOOT/BOOTX64.EFI", "");
    path3(dst, sizeof(dst), esp_root, "/EFI/BOOT/BOOTX64.EFI", "");
    if (!copy_file(src, dst)) {
        say("UEFI fallback bootloader copy failed.\n");
        return 0;
    }

    path3(src, sizeof(src), media_root, "/boot/grub/fonts/unicode.pf2", "");
    path3(dst, sizeof(dst), esp_root, "/boot/grub/fonts/unicode.pf2", "");
    copy_file(src, dst);

    if (!install_target_boot_branding(media_root, esp_root)) {
        say("Installed boot branding copy failed.\n");
        return 0;
    }

    path3(src, sizeof(src), media_root, "/boot/vmlinuz-kiki", "");
    path3(dst, sizeof(dst), esp_root, "/boot/vmlinuz-kiki", "");
    if (!copy_file(src, dst)) {
        say("Kernel copy to ESP failed.\n");
        return 0;
    }
    path3(dst, sizeof(dst), target_root, "/boot/vmlinuz-kiki", "");
    if (!copy_file(src, dst)) {
        say("Kernel copy to target root failed.\n");
        return 0;
    }

    path3(src, sizeof(src), media_root, "/boot/initramfs-kiki-installed.img", "");
    if (!file_exists(src)) {
        path3(src, sizeof(src), media_root, "/boot/initramfs-kiki.img", "");
    }
    path3(dst, sizeof(dst), esp_root, "/boot/initramfs-kiki.img", "");
    if (!copy_file(src, dst)) {
        say("Installed initramfs copy to ESP failed.\n");
        return 0;
    }
    path3(dst, sizeof(dst), target_root, "/boot/initramfs-kiki.img", "");
    if (!copy_file(src, dst)) {
        say("Installed initramfs copy to target root failed.\n");
        return 0;
    }

    if (!write_installed_boot_config(esp_root, root_part)) {
        say("Installed GRUB config write failed.\n");
        return 0;
    }
    return 1;
}

static int run_partition_command(const char *command) {
    char tool[32];
    char device[128];
    size_t i = 0;
    size_t used = 0;
    while (command[i] == ' ' || command[i] == '\t') {
        i++;
    }
    while (command[i] && command[i] != ' ' && command[i] != '\t' && used + 1 < sizeof(tool)) {
        tool[used++] = command[i++];
    }
    tool[used] = 0;
    while (command[i] == ' ' || command[i] == '\t') {
        i++;
    }
    used = 0;
    while (command[i] && command[i] != ' ' && command[i] != '\t' && used + 1 < sizeof(device)) {
        device[used++] = command[i++];
    }
    device[used] = 0;
    if (!device[0] || !starts_with(device, "/dev/")) {
        say("Partition command needs a disk path, for example: fdisk /dev/sda\n");
        return 0;
    }
    if (is_whole_disk_path(device)) {
        remember_preferred_install_disk(device);
    }
    if (kstrcmp(tool, "fdisk") == 0) {
        char *argv[] = {"/sbin/fdisk", device, NULL};
        return run_program("/sbin/fdisk", argv) == 0;
    }
    if (kstrcmp(tool, "cfdisk") == 0) {
        char *argv[] = {"/sbin/cfdisk", device, NULL};
        return run_program("/sbin/cfdisk", argv) == 0;
    }
    say("Unsupported partition command. Use fdisk or cfdisk.\n");
    return 0;
}

static int prompt_whole_disk(char *target, size_t target_size) {
    char default_target[128];
    target[0] = 0;
    default_target[0] = 0;
    get_default_install_disk(default_target, sizeof(default_target));
    if (default_target[0]) {
        say("Target whole disk [");
        say(default_target);
        say("]: ");
    } else {
        say("Target whole disk, for example /dev/sda or /dev/vda: ");
    }
    if (read_line(target, target_size) != 0) {
        return 0;
    }
    if (!target[0] && default_target[0]) {
        copy_string(target, target_size, default_target);
    }
    if (!is_whole_disk_path(target)) {
        say("Invalid target disk. Enter a whole disk such as /dev/sda, not a partition such as /dev/sda1.\n");
        return 0;
    }
    remember_preferred_install_disk(target);
    return 1;
}

static void run_partition_editor(const char *tool) {
    char target[128];
    char command[192];
    size_t out = 0;
    if (!prompt_whole_disk(target, sizeof(target))) {
        return;
    }
    say("\nOpening ");
    say(tool);
    say(" for ");
    say(target);
    say(". Save/write inside the editor when you are done.\n");
    say("After leaving the editor, the installer will refresh the kernel partition view.\n\n");
    out = append_string(command, sizeof(command), out, tool);
    out = append_string(command, sizeof(command), out, " ");
    append_string(command, sizeof(command), out, target);
    if (run_partition_command(command)) {
        say("\nPartition editor exited successfully.\n");
    } else {
        say("\nPartition editor exited with an error or without changes.\n");
    }
    remember_preferred_install_disk(target);
    ksys(SYS_sync, 0, 0, 0, 0, 0, 0);
    int fd = kopen(target, O_RDONLY);
    if (fd >= 0) {
        ksys(SYS_ioctl, fd, BLKRRPART, 0, 0, 0, 0);
        kclose(fd);
    }
    sleep_msec(600);
    show_disk_tools();
}

static void disk_menu(void) {
    char choice[16];
    for (;;) {
        tui_header("Disk");
        show_disk_tools();
        say("\nDisk actions\n");
        say("------------\n");
        say("1) Open cfdisk on a disk\n");
        say("2) Open fdisk on a disk\n");
        say("3) Refresh disk and partition status\n");
        say("4) Back to installer\n");
        say("\nSelect [1]: ");
        if (read_line(choice, sizeof(choice)) != 0) {
            continue;
        }
        if (!choice[0] || kstrcmp(choice, "1") == 0) {
            run_partition_editor("cfdisk");
            tui_wait();
        } else if (kstrcmp(choice, "2") == 0) {
            run_partition_editor("fdisk");
            tui_wait();
        } else if (kstrcmp(choice, "3") == 0) {
            continue;
        } else if (kstrcmp(choice, "4") == 0 || kstrcmp(choice, "b") == 0 || kstrcmp(choice, "B") == 0 || kstrcmp(choice, "q") == 0 || kstrcmp(choice, "Q") == 0) {
            return;
        } else {
            say("Unknown selection.\n");
            tui_wait();
        }
    }
}

static void detect_manual_partition_defaults(char *disk, size_t disk_size, char *esp_part, size_t esp_size, char *swap_part, size_t swap_size, char *root_part, size_t root_size) {
    char candidate1[160];
    char candidate2[160];
    char candidate3[160];
    disk[0] = 0;
    esp_part[0] = 0;
    swap_part[0] = 0;
    root_part[0] = 0;
    if (!get_default_install_disk(disk, disk_size)) {
        return;
    }
    partition_path(disk, 1, candidate1, sizeof(candidate1));
    partition_path(disk, 2, candidate2, sizeof(candidate2));
    partition_path(disk, 3, candidate3, sizeof(candidate3));
    if (is_partition_path(candidate1)) {
        copy_string(esp_part, esp_size, candidate1);
    }
    if (is_partition_path(candidate3)) {
        if (is_partition_path(candidate2)) {
            copy_string(swap_part, swap_size, candidate2);
        }
        copy_string(root_part, root_size, candidate3);
    } else if (is_partition_path(candidate2)) {
        copy_string(root_part, root_size, candidate2);
    }
}

static void show_manual_partition_defaults(const char *disk, const char *esp_part, const char *swap_part, const char *root_part) {
    if (!disk[0] || (!esp_part[0] && !swap_part[0] && !root_part[0])) {
        return;
    }
    say("\nDetected partition candidates from ");
    say(disk);
    say(":\n");
    if (esp_part[0]) {
        say("  ESP:  ");
        say(esp_part);
        say("\n");
    }
    if (swap_part[0]) {
        say("  swap: ");
        say(swap_part);
        say("\n");
    }
    if (root_part[0]) {
        say("  root: ");
        say(root_part);
        say("\n");
    }
}

static int prompt_partition_path(const char *label, const char *example, const char *default_path, char *out, size_t out_size, int required) {
    out[0] = 0;
    say(label);
    if (default_path && default_path[0] && is_partition_path(default_path)) {
        say(" [");
        say(default_path);
        say("]");
    } else if (example && example[0]) {
        say(", for example ");
        say(example);
    }
    if (!required) {
        say(" or type none");
    }
    say(": ");
    if (read_line(out, out_size) != 0) {
        return 0;
    }
    if (!out[0] && default_path && default_path[0] && is_partition_path(default_path)) {
        copy_string(out, out_size, default_path);
    }
    if (!required && (out[0] == 0 || kstrcmp(out, "none") == 0 || kstrcmp(out, "NONE") == 0 || kstrcmp(out, "no") == 0 || kstrcmp(out, "NO") == 0)) {
        out[0] = 0;
        return 1;
    }
    if (!out[0] || !starts_with(out, "/dev/") || !is_partition_path(out)) {
        say("Invalid partition path. Enter a partition such as ");
        say(example);
        say(required ? ".\n" : ", or type none.\n");
        return 0;
    }
    return 1;
}

struct account_setup {
    char admin_user[32];
    char admin_password[96];
    int lock_root;
};

struct network_setup {
    int enabled;
    int dhcp4;
    int ipv6_ra;
    char match_name[96];
    char address[96];
    char gateway[96];
    char dns[160];
    char ntp[160];
};

#define INSTALL_PLAN_PATH "/run/kiki/install-plan.yaml"
#define TARGET_INSTALL_PLAN_PATH "/mnt/target/var/lib/ki2/install-plan.yaml"

struct gui_install_request {
    char source[24];
    char plan_path[256];
    char target_disk[128];
    char swap_mode[16];
    char hostname[64];
    char admin_user[32];
    char admin_password[96];
    char destructive_confirm[192];
    char locale[64];
    char keymap[32];
    char timezone[64];
    char network_mode[16];
    char network_interface[96];
    char address[96];
    char gateway[96];
    char dns[160];
    char profile[PACKAGE_NAME_LEN];
    char runtime[32];
    char ai_mode[16];
    char ai_endpoint[256];
    char packages[MAX_SELECTED_PACKAGES][PACKAGE_NAME_LEN];
    int package_count;
};

static const char *request_frontend = "gtk";

struct install_plan {
    int online;
    char frontend[16];
    char channel[96];
    char source_commit[41];
    char source_state[32];
    char source_archive_sha256[65];
    char source_tree_sha256[65];
    char input_manifest_sha256[65];
    char repository_index_sha256[65];
    int quick_mode;
    int unattended_mode;
    int auto_layout;
    int has_swap;
    char media_root[256];
    char index_path[384];
    char target_disk[128];
    char esp_part[160];
    char swap_part[160];
    char root_part[160];
    char hostname[64];
    u64 disk_mib;
    u64 mem_mib;
    u64 esp_mib;
    u64 swap_mib;
    u64 root_mib;
    struct account_setup account;
    struct network_setup network;
};

static int is_lower_alpha(char ch) {
    return ch >= 'a' && ch <= 'z';
}

static int is_digit(char ch) {
    return ch >= '0' && ch <= '9';
}

static int is_valid_username(const char *value) {
    size_t len = kstrlen(value);
    if (len < 1 || len > 31 || kstrcmp(value, "root") == 0) {
        return 0;
    }
    if (!(is_lower_alpha(value[0]) || value[0] == '_')) {
        return 0;
    }
    for (size_t i = 1; value[i]; i++) {
        char ch = value[i];
        if (!(is_lower_alpha(ch) || is_digit(ch) || ch == '_' || ch == '-')) {
            return 0;
        }
    }
    return 1;
}

static int collect_account_setup(struct account_setup *account, int unattended_mode) {
    char input[128];
    copy_string(account->admin_user, sizeof(account->admin_user), "kiki");
    account->admin_password[0] = 0;
    account->lock_root = 1;

    say("\nUser setup\n");
    say("----------\n");
    say("Root login is disabled by default. The kiki user is added to the sudo group.\n");
    if (unattended_mode) {
#ifdef KIKI_LAB_INSTALL
        copy_string(account->admin_password, sizeof(account->admin_password), "kiki");
        say("Autoinstall uses lab defaults: user kiki, password kiki, root locked.\n");
        return 1;
#else
        return 0;
#endif
    }
    say("Admin username [kiki]: ");
    if (read_line(input, sizeof(input)) == 0 && input[0]) {
        if (!is_valid_username(input)) {
            say("Invalid username. Use lowercase letters, digits, '_' or '-', and do not use root.\n");
            say("Using default admin user: kiki\n");
        } else {
            copy_string(account->admin_user, sizeof(account->admin_user), input);
        }
    }

    if (!read_confirmed_password(account->admin_password, sizeof(account->admin_password))) return 0;

    say("Disable direct root login? [Y/n]: ");
    if (read_line(input, sizeof(input)) == 0 && (kstrcmp(input, "n") == 0 || kstrcmp(input, "N") == 0)) {
        account->lock_root = 0;
        say("Root login will be enabled with the same password as the admin user.\n");
    }
    return 1;
}

static void collect_network_setup(struct network_setup *network, int quick_mode) {
    char input[192];
    copy_string(network->match_name, sizeof(network->match_name), "en* eth*");
    copy_string(network->address, sizeof(network->address), "");
    copy_string(network->gateway, sizeof(network->gateway), "");
    copy_string(network->dns, sizeof(network->dns), "");
    copy_string(network->ntp, sizeof(network->ntp), "");
    network->enabled = 1;
    network->dhcp4 = 1;
    network->ipv6_ra = 1;

    say("\nNetwork setup\n");
    say("-------------\n");
    say("Default: systemd-networkd DHCP for wired interfaces (en* eth*).\n");
    if (quick_mode) {
        say("Quick VM install uses the default DHCP profile.\n");
        return;
    }

    say("Network mode [dhcp] (dhcp/static/off): ");
    if (read_line(input, sizeof(input)) == 0 && input[0]) {
        if (kstrcmp(input, "off") == 0 || kstrcmp(input, "none") == 0 || kstrcmp(input, "disabled") == 0) {
            network->enabled = 0;
            network->dhcp4 = 0;
            network->ipv6_ra = 0;
            say("Network autoconfiguration will be disabled in the target rootfs.\n");
            return;
        }
        if (kstrcmp(input, "static") == 0 || kstrcmp(input, "STATIC") == 0) {
            network->dhcp4 = 0;
            network->ipv6_ra = 0;
            say("Interface match [en* eth*]: ");
            if (read_line(input, sizeof(input)) == 0 && input[0]) {
                copy_string(network->match_name, sizeof(network->match_name), input);
            }
            say("Static IPv4 address with prefix, for example 192.168.122.50/24: ");
            if (read_line(input, sizeof(input)) != 0 || !input[0]) {
                say("No static address entered. Falling back to DHCP.\n");
                network->dhcp4 = 1;
                network->ipv6_ra = 1;
                return;
            }
            copy_string(network->address, sizeof(network->address), input);
            say("Gateway [none]: ");
            if (read_line(input, sizeof(input)) == 0 && input[0] && kstrcmp(input, "none") != 0) {
                copy_string(network->gateway, sizeof(network->gateway), input);
            }
            say("DNS servers, space separated [none]: ");
            if (read_line(input, sizeof(input)) == 0 && input[0] && kstrcmp(input, "none") != 0) {
                copy_string(network->dns, sizeof(network->dns), input);
            }
            say("NTP servers, space separated [none]: ");
            if (read_line(input, sizeof(input)) == 0 && input[0] && kstrcmp(input, "none") != 0) {
                copy_string(network->ntp, sizeof(network->ntp), input);
            }
            say("Static network profile will be written to the target rootfs.\n");
            return;
        }
        if (kstrcmp(input, "dhcp") != 0 && kstrcmp(input, "DHCP") != 0) {
            say("Unknown network mode. Using DHCP.\n");
        }
    }

    say("Interface match [en* eth*]: ");
    if (read_line(input, sizeof(input)) == 0 && input[0]) {
        copy_string(network->match_name, sizeof(network->match_name), input);
    }

    say("Accept IPv6 router advertisements? [Y/n]: ");
    if (read_line(input, sizeof(input)) == 0 && (kstrcmp(input, "n") == 0 || kstrcmp(input, "N") == 0)) {
        network->ipv6_ra = 0;
    }
}

static int selected_network_mac(const char *sysfs, const char *name, char *mac, size_t size) {
    if (!name[0] || kstrlen(name) > 15 || size < 18) return 0;
    if (kstrcmp(name, ".") == 0 || kstrcmp(name, "..") == 0) return 0;
    for (size_t i = 0; name[i]; i++) {
        char c = name[i];
        if (!((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') ||
              (c >= '0' && c <= '9') || c == '_' || c == '-' || c == '.')) return 0;
    }
    char base[256], path[256], value[64];
    path3(base, sizeof(base), sysfs, "/", name);
    path3(path, sizeof(path), base, "/address", "");
    if (!read_text_file(path, value, sizeof(value)) || kstrlen(value) != 17) return 0;
    for (size_t i = 0; i < 17; i++) {
        char c = value[i];
        if (i % 3 == 2) { if (c != ':') return 0; }
        else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') ||
                   (c >= 'A' && c <= 'F'))) return 0;
    }
    if (kstrcmp(value, "00:00:00:00:00:00") == 0) return 0;
    copy_string(mac, size, value);
    return 1;
}

static int write_target_networkmanager_config(const char *target_root, const struct network_setup *network) {
    char daemon[256];
    path3(daemon, sizeof(daemon), target_root, "/usr/sbin/NetworkManager", "");
    if (!file_exists(daemon)) return 1;
    char mac[18];
    mac[0] = 0;
    selected_network_mac("/sys/class/net", network->match_name, mac, sizeof(mac));
    char *argv[] = {"/usr/bin/python3", "/usr/lib/kiki-installer/ki2network.py",
        "--target-root", (char *)target_root, "--interface", (char *)network->match_name,
        "--mode", !network->enabled ? "disabled" : (network->dhcp4 ? "dhcp" : "static"),
        "--mac", mac, "--address", (char *)network->address, "--gateway", (char *)network->gateway,
        "--dns", (char *)network->dns, "--ntp", (char *)network->ntp,
        "--ipv6", network->ipv6_ra ? "auto" : "disabled", NULL};
    return run_program("/usr/bin/python3", argv) == 0;
}

static int write_target_network_config(const char *target_root, const struct network_setup *network) {
    char path[256];
    char text[1536];
    size_t out = 0;
    mkdir_p("/mnt/target/etc/systemd/network", 0755);
    path3(path, sizeof(path), target_root, "/etc/systemd/network/20-wired.network", "");

    out = append_string(text, sizeof(text), out, "# KIKI installer generated systemd-networkd profile\n");
    if (!network->enabled) {
        out = append_string(text, sizeof(text), out, "# Network autoconfiguration disabled by installer plan.\n");
        return write_text_file(path, text) && write_target_networkmanager_config(target_root, network);
    }
    char mac[18];
    out = append_string(text, sizeof(text), out, "\n[Match]\n");
    if (selected_network_mac("/sys/class/net", network->match_name, mac, sizeof(mac))) {
        /* The selected NIC can be renamed by udev after installation. */
        out = append_string(text, sizeof(text), out, "MACAddress=");
        out = append_string(text, sizeof(text), out, mac);
    } else {
        out = append_string(text, sizeof(text), out, "Name=");
        out = append_string(text, sizeof(text), out, network->match_name[0] ? network->match_name : "en* eth*");
    }
    out = append_string(text, sizeof(text), out, "\n\n[Link]\nRequiredForOnline=routable\n\n[Network]\n");
    if (network->dhcp4) {
        out = append_string(text, sizeof(text), out, "DHCP=ipv4\n");
        if (network->dns[0]) {
            out = append_string(text, sizeof(text), out, "DNS=");
            out = append_string(text, sizeof(text), out, network->dns);
            out = append_string(text, sizeof(text), out, "\n");
        }
    } else {
        out = append_string(text, sizeof(text), out, "DHCP=no\n");
        if (network->address[0]) {
            out = append_string(text, sizeof(text), out, "Address=");
            out = append_string(text, sizeof(text), out, network->address);
            out = append_string(text, sizeof(text), out, "\n");
        }
        if (network->gateway[0]) {
            out = append_string(text, sizeof(text), out, "Gateway=");
            out = append_string(text, sizeof(text), out, network->gateway);
            out = append_string(text, sizeof(text), out, "\n");
        }
        if (network->dns[0]) {
            out = append_string(text, sizeof(text), out, "DNS=");
            out = append_string(text, sizeof(text), out, network->dns);
            out = append_string(text, sizeof(text), out, "\n");
        }
        if (network->ntp[0]) {
            out = append_string(text, sizeof(text), out, "NTP=");
            out = append_string(text, sizeof(text), out, network->ntp);
            out = append_string(text, sizeof(text), out, "\n");
        }
    }
    out = append_string(text, sizeof(text), out, "IPv6AcceptRA=");
    out = append_string(text, sizeof(text), out, network->ipv6_ra ? "yes\n" : "no\n");
    out = append_string(text, sizeof(text), out, "LinkLocalAddressing=ipv6\n");
    out = append_string(text, sizeof(text), out, "LLDP=yes\n");
    out = append_string(text, sizeof(text), out, "EmitLLDP=nearest-bridge\n");
    out = append_string(text, sizeof(text), out, "LLMNR=no\n");
    out = append_string(text, sizeof(text), out, "MulticastDNS=no\n");
    if (network->dhcp4) {
        out = append_string(text, sizeof(text), out, "\n[DHCPv4]\nClientIdentifier=mac\nUseDNS=");
        out = append_string(text, sizeof(text), out, network->dns[0] ? "no" : "yes");
        out = append_string(text, sizeof(text), out, "\nUseNTP=yes\nUseHostname=no\nRouteMetric=100\n");
    }
    if (network->dns[0] && network->ipv6_ra) {
        out = append_string(text, sizeof(text), out, "\n[IPv6AcceptRA]\nUseDNS=no\n");
    }
    if (!write_text_file(path, text)) {
        return 0;
    }

    path3(path, sizeof(path), target_root, "/etc/systemd/resolved.conf", "");
    const char *resolved =
        "[Resolve]\n"
        "DNSStubListener=yes\n"
        "LLMNR=no\n"
        "MulticastDNS=no\n"
        "# Compatibility default; administrators may opt in via resolved.conf.d.\n"
        "DNSSEC=no\n"
        "Cache=yes\n";
    if (!write_text_file(path, resolved)) {
        return 0;
    }

    path3(path, sizeof(path), target_root, "/etc/resolv.conf", "");
    const char *resolv =
        "# Managed by KIKI base-files and systemd-resolved.\n"
        "nameserver 127.0.0.53\n"
        "options edns0 trust-ad\n";
    return write_text_file(path, resolv) && write_target_networkmanager_config(target_root, network);
}

#define KIKI_LAB_PASSWORD_HASH "$6$kikios$KUKwYGxYpK8DOS7AuW2xnrcIqxFBDlgxcpg0h4RTgaE/cYUCvO1cYJNm3j2VHBOCpdvJ1Dvlt0BYdN8.SOew00"

static int line_name_matches(const char *line, long line_len, const char *name) {
    long i = 0;
    while (name[i]) {
        if (i >= line_len || line[i] != name[i]) {
            return 0;
        }
        i++;
    }
    return i < line_len && line[i] == ':';
}

static int file_has_named_entry(const char *path, const char *name) {
    long len = 0;
    if (!read_small_file_raw(path, package_index_buffer, sizeof(package_index_buffer), &len)) {
        return 0;
    }
    long start = 0;
    for (long pos = 0; pos <= len; pos++) {
        if (pos == len || package_index_buffer[pos] == '\n') {
            if (line_name_matches(package_index_buffer + start, pos - start, name)) {
                return 1;
            }
            start = pos + 1;
        }
    }
    return 0;
}

static int ensure_named_line(const char *path, const char *name, const char *line, long mode) {
    if (file_has_named_entry(path, name)) {
        chmod_path(path, mode);
        return 1;
    }
    return append_text_file_mode(path, line, mode);
}

static int line_has_group_member(const char *line, long line_len, const char *member) {
    int colon_count = 0;
    long start = -1;
    long member_len = (long)kstrlen(member);
    for (long i = 0; i < line_len; i++) {
        if (line[i] == ':') {
            colon_count++;
            if (colon_count == 3) {
                start = i + 1;
                break;
            }
        }
    }
    if (start < 0) {
        return 0;
    }
    for (long pos = start; pos <= line_len; pos++) {
        if (pos == line_len || line[pos] == ',') {
            long token_len = pos - start;
            if (token_len == member_len) {
                int same = 1;
                for (long j = 0; j < member_len; j++) {
                    if (line[start + j] != member[j]) {
                        same = 0;
                        break;
                    }
                }
                if (same) {
                    return 1;
                }
            }
            start = pos + 1;
        }
    }
    return 0;
}

static size_t append_bytes(char *out, size_t out_size, size_t pos, const char *data, long len) {
    for (long i = 0; i < len && pos + 1 < out_size; i++) {
        out[pos++] = data[i];
    }
    if (out_size) {
        out[pos < out_size ? pos : out_size - 1] = 0;
    }
    return pos;
}

static int add_group_member(const char *path, const char *group, const char *gid, const char *member) {
    long len = 0;
    size_t out = 0;
    int found = 0;
    if (!read_small_file_raw(path, package_index_buffer, sizeof(package_index_buffer), &len)) {
        out = append_string(copy_buffer, sizeof(copy_buffer), out, group);
        out = append_string(copy_buffer, sizeof(copy_buffer), out, ":x:");
        out = append_string(copy_buffer, sizeof(copy_buffer), out, gid);
        out = append_string(copy_buffer, sizeof(copy_buffer), out, ":");
        out = append_string(copy_buffer, sizeof(copy_buffer), out, member);
        out = append_string(copy_buffer, sizeof(copy_buffer), out, "\n");
        return write_text_file_mode(path, copy_buffer, 0644);
    }

    long start = 0;
    for (long pos = 0; pos <= len; pos++) {
        if (pos == len || package_index_buffer[pos] == '\n') {
            if (pos == len && start == len) {
                break;
            }
            long line_len = pos - start;
            if (line_name_matches(package_index_buffer + start, line_len, group)) {
                found = 1;
                out = append_bytes(copy_buffer, sizeof(copy_buffer), out, package_index_buffer + start, line_len);
                if (!line_has_group_member(package_index_buffer + start, line_len, member)) {
                    if (line_len > 0 && package_index_buffer[start + line_len - 1] != ':' && package_index_buffer[start + line_len - 1] != ',') {
                        out = append_char(copy_buffer, sizeof(copy_buffer), out, ',');
                    }
                    out = append_string(copy_buffer, sizeof(copy_buffer), out, member);
                }
                out = append_char(copy_buffer, sizeof(copy_buffer), out, '\n');
            } else {
                out = append_bytes(copy_buffer, sizeof(copy_buffer), out, package_index_buffer + start, line_len);
                out = append_char(copy_buffer, sizeof(copy_buffer), out, '\n');
            }
            start = pos + 1;
        }
    }
    if (!found) {
        out = append_string(copy_buffer, sizeof(copy_buffer), out, group);
        out = append_string(copy_buffer, sizeof(copy_buffer), out, ":x:");
        out = append_string(copy_buffer, sizeof(copy_buffer), out, gid);
        out = append_string(copy_buffer, sizeof(copy_buffer), out, ":");
        out = append_string(copy_buffer, sizeof(copy_buffer), out, member);
        out = append_string(copy_buffer, sizeof(copy_buffer), out, "\n");
    }
    return write_text_file_mode(path, copy_buffer, 0644);
}

static int write_target_lab_admin_account(const char *target_root, const struct account_setup *account) {
    char path[256];
    char line[384];
    char home[256];
    size_t out = 0;

    path3(home, sizeof(home), target_root, "/home/", account->admin_user);
    mkdir_p(home, 0750);
    chown_path(home, 1000, 1000);
    chmod_path(home, 0750);

    path3(path, sizeof(path), target_root, "/etc/passwd", "");
    out = 0;
    out = append_string(line, sizeof(line), out, account->admin_user);
    out = append_string(line, sizeof(line), out, ":x:1000:1000:KIKI Administrator:/home/");
    out = append_string(line, sizeof(line), out, account->admin_user);
    out = append_string(line, sizeof(line), out, ":/bin/sh\n");
    if (!ensure_named_line(path, account->admin_user, line, 0644)) {
        say("Failed to write admin passwd entry.\n");
        return 0;
    }

    path3(path, sizeof(path), target_root, "/etc/group", "");
    out = 0;
    out = append_string(line, sizeof(line), out, account->admin_user);
    out = append_string(line, sizeof(line), out, ":x:1000:\n");
    if (!ensure_named_line(path, account->admin_user, line, 0644)) {
        say("Failed to write admin group entry.\n");
        return 0;
    }
    if (!add_group_member(path, "sudo", "27", account->admin_user)) {
        say("Failed to add admin user to sudo group.\n");
        return 0;
    }

    path3(path, sizeof(path), target_root, "/etc/shadow", "");
    out = 0;
    out = append_string(line, sizeof(line), out, account->admin_user);
    out = append_string(line, sizeof(line), out, ":");
    out = append_string(line, sizeof(line), out, KIKI_LAB_PASSWORD_HASH);
    out = append_string(line, sizeof(line), out, ":20000:0:99999:7:::\n");
    if (!ensure_named_line(path, account->admin_user, line, 0600)) {
        say("Failed to write admin shadow entry.\n");
        return 0;
    }

    path3(path, sizeof(path), target_root, "/etc/gshadow", "");
    out = 0;
    out = append_string(line, sizeof(line), out, account->admin_user);
    out = append_string(line, sizeof(line), out, ":!::\n");
    ensure_named_line(path, account->admin_user, line, 0600);
    return 1;
}

static int write_target_login_notice(const char *target_root, const struct account_setup *account) {
    char path[256];
    char text[512];
    size_t out = 0;
    path3(path, sizeof(path), target_root, "/etc/issue", "");
    out = append_string(text, sizeof(text), out, "KIKI OS \\r (\\l)\n\n");
    out = append_string(text, sizeof(text), out, "Login with the KIKI administrator account created by the installer:\n");
    out = append_string(text, sizeof(text), out, "  user: ");
    out = append_string(text, sizeof(text), out, account->admin_user);
    out = append_string(text, sizeof(text), out, "\n");
    out = append_string(text, sizeof(text), out, "  password: configured during installation");
#ifdef KIKI_LAB_INSTALL
    if (kstrcmp(account->admin_password, "kiki") == 0) {
        out = append_string(text, sizeof(text), out, " (lab default: kiki)");
    }
#endif
    append_string(text, sizeof(text), out, "\n\n");
    return write_text_file(path, text);
}

static int write_target_sudoers(const char *target_root) {
    char path[256];
    mkdir_p("/mnt/target/etc/sudoers.d", 0750);
    path3(path, sizeof(path), target_root, "/etc/sudoers.d/kiki-admin", "");
    return write_text_file_mode(path, "%sudo ALL=(ALL:ALL) ALL\n", 0440);
}

static int apply_target_account_setup(const char *target_root, const struct account_setup *account, int lab_account_mode) {
    char chpasswd_input[256];
    size_t out = 0;
    char *argv_useradd[] = {
        "/usr/sbin/useradd",
        "-m",
        "-G",
        "sudo",
        "-s",
        "/bin/sh",
        (char *)account->admin_user,
        NULL,
    };
    char *argv_chpasswd[] = {"/usr/sbin/chpasswd", "-c", "SHA512", NULL};
    char *argv_lock_root[] = {"/usr/bin/passwd", "-l", "root", NULL};

    say("Creating admin user: ");
    say(account->admin_user);
    say("\n");
    char *policy[] = {"/bin/sh", "-c",
        "set -eu; mkdir -p /var/mail; "
        "sed -i '/^[[:space:]]*ENCRYPT_METHOD[[:space:]]/d' /etc/login.defs; "
        "printf '\\nENCRYPT_METHOD SHA512\\n' >> /etc/login.defs; "
        "grep -qx 'ENCRYPT_METHOD SHA512' /etc/login.defs", NULL};
    if (run_chroot_program(target_root, policy[0], policy) != 0) {
        say("Password policy preparation failed.\n");
        return 0;
    }
    if (lab_account_mode) {
#ifdef KIKI_LAB_INSTALL
        say("Writing lab default admin account directly for deterministic VM login.\n");
        if (!write_target_lab_admin_account(target_root, account)) {
            return 0;
        }
        if (!write_target_sudoers(target_root)) {
            say("Failed to write sudoers policy.\n");
            return 0;
        }
        write_target_login_notice(target_root, account);
        if (!file_exists("/mnt/target/usr/bin/sudo") && !file_exists("/mnt/target/bin/sudo")) {
            say("sudo binary is not installed yet; sudoers policy is ready for the sudo package.\n");
        }
        return 1;
#else
        return 0;
#endif
    }

    if (run_chroot_program(target_root, "/usr/sbin/useradd", argv_useradd) != 0) {
        say("Admin user creation failed.\n");
        return 0;
    }

    out = append_string(chpasswd_input, sizeof(chpasswd_input), out, account->admin_user);
    out = append_string(chpasswd_input, sizeof(chpasswd_input), out, ":");
    out = append_string(chpasswd_input, sizeof(chpasswd_input), out, account->admin_password);
    append_string(chpasswd_input, sizeof(chpasswd_input), out, "\n");
    if (run_chroot_program_input(target_root, "/usr/sbin/chpasswd", argv_chpasswd, chpasswd_input) != 0) {
        say("Admin password setup failed.\n");
        return 0;
    }

    if (account->lock_root) {
        say("Locking direct root login...\n");
        if (run_chroot_program(target_root, "/usr/bin/passwd", argv_lock_root) != 0) {
            say("Root lock failed.\n");
            return 0;
        }
    } else {
        out = 0;
        out = append_string(chpasswd_input, sizeof(chpasswd_input), out, "root:");
        out = append_string(chpasswd_input, sizeof(chpasswd_input), out, account->admin_password);
        append_string(chpasswd_input, sizeof(chpasswd_input), out, "\n");
        if (run_chroot_program_input(target_root, "/usr/sbin/chpasswd", argv_chpasswd, chpasswd_input) != 0) {
            say("Root password setup failed.\n");
            return 0;
        }
    }

    char *verify[] = {"/bin/sh", "-c",
        "while IFS=: read -r name hash rest; do "
        "if [ \"$name\" = \"$1\" ]; then case $hash in "
        "'$6$'*) exit 0;; *) exit 1;; esac; fi; done < /etc/shadow; exit 1",
        "verify-password-format", (char *)account->admin_user, NULL};
    if (run_chroot_program(target_root, verify[0], verify) != 0 ||
        (!account->lock_root && (verify[4] = "root", run_chroot_program(target_root, verify[0], verify) != 0))) {
        say("Unexpected password storage format.\n");
        return 0;
    }

    if (!write_target_sudoers(target_root)) {
        say("Failed to write sudoers policy.\n");
        return 0;
    }
    write_target_login_notice(target_root, account);
    if (!file_exists("/mnt/target/usr/bin/sudo") && !file_exists("/mnt/target/bin/sudo")) {
        say("sudo binary is not installed yet; sudoers policy is ready for the sudo package.\n");
    }
    return 1;
}

static size_t append_yaml_kv_string(char *yaml, size_t yaml_size, size_t out, const char *indent, const char *key, const char *value) {
    out = append_string(yaml, yaml_size, out, indent);
    out = append_string(yaml, yaml_size, out, key);
    out = append_string(yaml, yaml_size, out, ": ");
    out = append_yaml_value(yaml, yaml_size, out, value);
    return append_string(yaml, yaml_size, out, "\n");
}

static size_t append_yaml_kv_bool(char *yaml, size_t yaml_size, size_t out, const char *indent, const char *key, int value) {
    out = append_string(yaml, yaml_size, out, indent);
    out = append_string(yaml, yaml_size, out, key);
    out = append_string(yaml, yaml_size, out, ": ");
    out = append_string(yaml, yaml_size, out, value ? "true" : "false");
    return append_string(yaml, yaml_size, out, "\n");
}

static size_t append_yaml_kv_u64(char *yaml, size_t yaml_size, size_t out, const char *indent, const char *key, u64 value) {
    out = append_string(yaml, yaml_size, out, indent);
    out = append_string(yaml, yaml_size, out, key);
    out = append_string(yaml, yaml_size, out, ": ");
    out = append_u64(yaml, yaml_size, out, value);
    return append_string(yaml, yaml_size, out, "\n");
}

static void build_install_plan(struct install_plan *plan, int quick_mode, int unattended_mode, int auto_layout, int has_swap, const char *media_root, const char *index_path, const char *target, const char *esp_part, const char *swap_part, const char *root_part, const char *hostname, u64 disk_mib, u64 mem_mib, u64 esp_mib, u64 swap_mib, u64 root_mib, const struct account_setup *account, const struct network_setup *network) {
    plan->online = 0;
    copy_string(plan->frontend, sizeof(plan->frontend), unattended_mode ? "unattended" : "cli");
    copy_string(plan->channel, sizeof(plan->channel), "unknown");
    plan->source_state[0] = 0;
    plan->source_commit[0] = plan->source_archive_sha256[0] = plan->source_tree_sha256[0] = 0;
    plan->input_manifest_sha256[0] = plan->repository_index_sha256[0] = 0;
    plan->quick_mode = quick_mode;
    plan->unattended_mode = unattended_mode;
    plan->auto_layout = auto_layout;
    plan->has_swap = has_swap;
    plan->disk_mib = disk_mib;
    plan->mem_mib = mem_mib;
    plan->esp_mib = esp_mib;
    plan->swap_mib = swap_mib;
    plan->root_mib = root_mib;
    copy_string(plan->media_root, sizeof(plan->media_root), media_root);
    copy_string(plan->index_path, sizeof(plan->index_path), index_path);
    copy_string(plan->target_disk, sizeof(plan->target_disk), auto_layout ? target : "");
    copy_string(plan->esp_part, sizeof(plan->esp_part), esp_part);
    copy_string(plan->swap_part, sizeof(plan->swap_part), has_swap ? swap_part : "");
    copy_string(plan->root_part, sizeof(plan->root_part), root_part);
    copy_string(plan->hostname, sizeof(plan->hostname), hostname && hostname[0] ? hostname : "localhost.localdomain");
    copy_string(plan->account.admin_user, sizeof(plan->account.admin_user), account->admin_user);
    copy_string(plan->account.admin_password, sizeof(plan->account.admin_password), "");
    plan->account.lock_root = account->lock_root;
    plan->network.enabled = network->enabled;
    plan->network.dhcp4 = network->dhcp4;
    plan->network.ipv6_ra = network->ipv6_ra;
    copy_string(plan->network.match_name, sizeof(plan->network.match_name), network->match_name);
    copy_string(plan->network.address, sizeof(plan->network.address), network->address);
    copy_string(plan->network.gateway, sizeof(plan->network.gateway), network->gateway);
    copy_string(plan->network.dns, sizeof(plan->network.dns), network->dns);
    copy_string(plan->network.ntp, sizeof(plan->network.ntp), network->ntp);
}

static int write_install_plan_yaml(const char *path, const struct install_plan *plan) {
    static char yaml[128 * 1024];
    size_t out = 0;
    mkdir_p("/run/kiki", 0755);

    out = append_string(yaml, sizeof(yaml), out, "install_plan:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "  ", "schema", "kiki-install-plan-v1");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "  ", "api_version", "kiki.io/v1alpha1");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "  ", "kind", "InstallPlan");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "  ", "generated_by", "kiki-stage1");
    out = append_string(yaml, sizeof(yaml), out, "  generation:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "frontend", plan->frontend);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "planner", kstrcmp(plan->frontend, "gtk") == 0 || kstrcmp(plan->frontend, "tui") == 0 ? "kiki-installer-tui" : "kiki-stage1");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "executor", "kiki-stage1");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "source_commit", plan->source_commit);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "source_state", plan->source_state);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "source_archive_sha256", plan->source_archive_sha256);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "source_tree_sha256", plan->source_tree_sha256);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "input_manifest_sha256", plan->input_manifest_sha256);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "  ", "mode", plan->unattended_mode ? "unattended" : plan->quick_mode ? "quick-vm" : "guided");
    out = append_string(yaml, sizeof(yaml), out, "  source:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "type", plan->online ? "official-online-repository" : "local-installer-media");
    if (plan->online) out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "repo_url", NETINSTALL_URL);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "media_root", plan->media_root);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "repo_index", plan->index_path);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "channel", plan->channel);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "index_sha256", plan->repository_index_sha256);
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "    ", "disconnected_install", !plan->online);
    out = append_string(yaml, sizeof(yaml), out, "  target:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "disk", plan->target_disk);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "partitioning", plan->auto_layout ? "auto-whole-disk" : "manual-existing-partitions");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "partition_table", plan->auto_layout ? "gpt" : "operator-managed");
    out = append_yaml_kv_u64(yaml, sizeof(yaml), out, "    ", "disk_mib", plan->disk_mib);
    out = append_yaml_kv_u64(yaml, sizeof(yaml), out, "    ", "memory_mib", plan->mem_mib);
    out = append_string(yaml, sizeof(yaml), out, "    filesystems:\n");
    out = append_string(yaml, sizeof(yaml), out, "      esp:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "path", plan->esp_part);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "type", "vfat");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "mountpoint", "/boot/efi");
    out = append_yaml_kv_u64(yaml, sizeof(yaml), out, "        ", "size_mib", plan->esp_mib);
    out = append_string(yaml, sizeof(yaml), out, "      swap:\n");
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "        ", "enabled", plan->has_swap);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "path", plan->swap_part);
    out = append_yaml_kv_u64(yaml, sizeof(yaml), out, "        ", "size_mib", plan->has_swap ? plan->swap_mib : 0);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "policy", selected_profile_is_kubernetes() ? "kubernetes-off" : plan->has_swap ? "system" : "disabled");
    out = append_string(yaml, sizeof(yaml), out, "      root:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "path", plan->root_part);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "type", "ext4");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "        ", "mountpoint", "/");
    out = append_yaml_kv_u64(yaml, sizeof(yaml), out, "        ", "size_mib", plan->root_mib);
    out = append_string(yaml, sizeof(yaml), out, "  identity:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "hostname", plan->hostname);
    out = append_string(yaml, sizeof(yaml), out, "  localization:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "locale", selected_locale);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "keymap", selected_keymap);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "timezone", selected_timezone);
    out = append_string(yaml, sizeof(yaml), out, "  network:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "manager", selected_index("NetworkManager") >= 0 ? "NetworkManager" : "systemd-networkd");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "resolver", "systemd-resolved");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "mode", !plan->network.enabled ? "off" : plan->network.dhcp4 ? "dhcp" : "static");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "interface_match", plan->network.match_name);
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "    ", "dhcp4", plan->network.dhcp4);
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "    ", "ipv6_accept_ra", plan->network.ipv6_ra);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "address", plan->network.address);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "gateway", plan->network.gateway);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "dns", plan->network.dns);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "ntp", plan->network.ntp);
    out = append_string(yaml, sizeof(yaml), out, "  users:\n");
    out = append_string(yaml, sizeof(yaml), out, "    admin:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "name", plan->account.admin_user);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "primary_group", plan->account.admin_user);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "shell", "/bin/sh");
    out = append_string(yaml, sizeof(yaml), out, "      supplementary_groups:\n");
    out = append_string(yaml, sizeof(yaml), out, "        - sudo\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "password", "runtime-input-not-written-to-plan");
    out = append_string(yaml, sizeof(yaml), out, "    root:\n");
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "      ", "locked", plan->account.lock_root);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "password", plan->account.lock_root ? "disabled" : "runtime-input-not-written-to-plan");
    out = append_string(yaml, sizeof(yaml), out, "  ai:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "mode", selected_ai_mode);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "endpoint", selected_ai_endpoint);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "model", selected_ai_model);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "console_tty", "tty1");
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "    ", "require_approval", 1);
    out = append_string(yaml, sizeof(yaml), out, "  packages:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "profile", selected_package_profile);
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "    ", "dependency_resolution", 0);
    if (selected_package_count == 0) {
        out = append_string(yaml, sizeof(yaml), out, "    selected: []\n");
    } else {
        out = append_string(yaml, sizeof(yaml), out, "    selected:\n");
        for (int i = 0; i < selected_package_count; i++) {
            out = append_string(yaml, sizeof(yaml), out, "      - ");
            out = append_yaml_value(yaml, sizeof(yaml), out, selected_packages[i]);
            out = append_string(yaml, sizeof(yaml), out, "\n");
        }
    }
    out = append_string(yaml, sizeof(yaml), out, "  services:\n");
    out = append_string(yaml, sizeof(yaml), out, selected_index("kiki-gnome-desktop") >= 0 ? "    default_target: graphical.target\n" : "    default_target: multi-user.target\n");
    out = append_string(yaml, sizeof(yaml), out, "    enable:\n");
    out = append_string(yaml, sizeof(yaml), out, "      - dbus.service\n");
    if (selected_index("kiki-gnome-desktop") >= 0) {
        out = append_string(yaml, sizeof(yaml), out, "      - gdm.service\n");
    } else if (kstrcmp(selected_ai_mode, "off") == 0) {
        out = append_string(yaml, sizeof(yaml), out, "      - getty@tty1.service\n");
    } else {
        if (kstrcmp(selected_ai_mode, "local") == 0) {
            out = append_string(yaml, sizeof(yaml), out, "      - kiki-llama-server.service\n");
        }
        out = append_string(yaml, sizeof(yaml), out, "      - kiki-ai-console-kmscon@tty1.service\n");
    }
    out = append_string(yaml, sizeof(yaml), out, "      - getty@tty2.service\n");
    out = append_string(yaml, sizeof(yaml), out, "      - systemd-logind.service\n");
    out = append_string(yaml, sizeof(yaml), out, selected_index("NetworkManager") >= 0 ? "      - NetworkManager.service\n" : "      - systemd-networkd.service\n");
    out = append_string(yaml, sizeof(yaml), out, "      - systemd-resolved.service\n");
    out = append_string(yaml, sizeof(yaml), out, "      - sshd.service\n");
    out = append_string(yaml, sizeof(yaml), out, "      - kiki-agent.service\n");
    if (selected_profile_is_kubernetes()) {
        if (selected_runtime_is_containerd()) {
            out = append_string(yaml, sizeof(yaml), out, "      - containerd.service\n");
        } else {
            out = append_string(yaml, sizeof(yaml), out, "      - crio.service\n");
        }
        out = append_string(yaml, sizeof(yaml), out, "      - kubelet.service\n");
        out = append_string(yaml, sizeof(yaml), out, "      - chronyd.service\n");
    }
    out = append_string(yaml, sizeof(yaml), out, "  boot:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "loader", "uefi-fallback-bootx64");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "kernel", "/boot/vmlinuz-kiki");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "initramfs", "/boot/initramfs-kiki.img");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "root", plan->root_part);
    out = append_string(yaml, sizeof(yaml), out, "  runtime:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "container_runtime", selected_profile_is_kubernetes() ? selected_container_runtime : "none");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "cgroup_driver", "systemd");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "swap_policy", selected_profile_is_kubernetes() ? "kubernetes-off" : plan->has_swap ? "system" : "disabled");
    out = append_string(yaml, sizeof(yaml), out, "  kubernetes:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "role", selected_kubernetes_role());
    out = append_string(yaml, sizeof(yaml), out, "    kubeadm:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "config_api", "kubeadm.k8s.io/v1beta4");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "action", selected_kubeadm_action());
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "config_template", selected_kubeadm_template());
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "config_output", "/etc/kubernetes/kiki/kubeadm.local.yaml");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "command", selected_kubeadm_command());
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "      ", "control_plane", selected_kubernetes_control_plane());
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "      ", "cri_socket", selected_kubeadm_cri_socket());
    out = append_string(yaml, sizeof(yaml), out, "  firewall:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "backend", "nftables");
    out = append_yaml_kv_bool(yaml, sizeof(yaml), out, "    ", "firewalld", selected_profile_is_kubernetes() && !selected_profile_is_kube_compute());
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "bridge_tool", "iproute2 bridge");
    out = append_string(yaml, sizeof(yaml), out, "  artifacts:\n");
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "runtime_plan", INSTALL_PLAN_PATH);
    out = append_yaml_kv_string(yaml, sizeof(yaml), out, "    ", "installed_plan", "/var/lib/ki2/install-plan.yaml");

    return write_text_file(path, yaml);
}

static void show_saved_install_plan(void) {
    if (!file_exists(INSTALL_PLAN_PATH)) {
        say("No install plan has been generated yet.\n");
        say("Use Start install to create and review one.\n");
        return;
    }
    show_file("install-plan.yaml", INSTALL_PLAN_PATH);
}

static void show_account_status(void) {
    say("\nAccount\n");
    say("-------\n");
    say("default admin user: kiki\n");
    say("sudo: enabled\n");
    say("direct root login: locked by default\n");
    say("password: collected during Start install and not written to install-plan.yaml\n");
}

static void show_runtime_status(void) {
    say("\nRuntime\n");
    say("-------\n");
    if (selected_profile_is_kubernetes()) {
        say("selected runtime: ");
        say(selected_container_runtime);
        say("\n");
    } else {
        say("selected runtime: none\n");
    }
    say("Kubernetes bootstrap/control/compute profiles support CRI-O or containerd with systemd cgroup driver.\n");
    say("firewall backend direction: nftables/firewalld packages\n");
    say("Kubernetes profiles keep swap off; minimal-systemd keeps normal swap.\n");
}

static int write_target_localization_and_ai(void) {
    char content[512];
    size_t out = 0;
    mkdir_p("/mnt/target/etc/kiki", 0755);

    out = append_string(content, sizeof(content), out, "LANG=");
    out = append_string(content, sizeof(content), out, selected_locale);
    append_string(content, sizeof(content), out, "\n");
    if (!write_text_file("/mnt/target/etc/locale.conf", content)) {
        return 0;
    }
    out = 0;
    out = append_string(content, sizeof(content), out, "KEYMAP=");
    out = append_string(content, sizeof(content), out, selected_keymap);
    append_string(content, sizeof(content), out, "\n");
    if (!write_text_file("/mnt/target/etc/vconsole.conf", content)) {
        return 0;
    }
    out = 0;
    out = append_string(content, sizeof(content), out, selected_timezone);
    append_string(content, sizeof(content), out, "\n");
    if (!write_text_file("/mnt/target/etc/timezone", content)) {
        return 0;
    }
    {
        char zone_source[160];
        size_t zone_out = 0;
        zone_out = append_string(zone_source, sizeof(zone_source), zone_out, "/usr/share/zoneinfo/");
        append_string(zone_source, sizeof(zone_source), zone_out, selected_timezone);
        char *argv[] = {"/bin/sh", "-c",
            "test -f \"$1\" && test -s \"$1\" && test -r \"$1\" && ln -sfnT -- \"$1\" /etc/localtime",
            "kiki-set-timezone", zone_source, NULL};
        if (run_chroot_program("/mnt/target", "/bin/sh", argv) != 0) {
            say("Selected timezone could not be applied.\n");
            say("Expected timezone data from tzdata: ");
            say(zone_source);
            say("\nCheck that this IANA timezone exists in the installed tzdata package.\n");
            return 0;
        }
    }

    if (kstrcmp(selected_ai_mode, "off") != 0) {
        out = 0;
        out = append_string(content, sizeof(content), out, "{\n  \"endpoint\": \"");
        out = append_string(content, sizeof(content), out, selected_ai_endpoint);
        out = append_string(content, sizeof(content), out, "\",\n  \"model\": \"");
        out = append_string(content, sizeof(content), out, selected_ai_model);
        out = append_string(content, sizeof(content), out, "\",\n  \"audit_log\": \"/var/log/kiki/ai-console.jsonl\"\n}\n");
        if (!write_text_file("/mnt/target/etc/kiki/ai-console.json", content)) {
            return 0;
        }
    }
    return 1;
}

static void run_installer_shell(void) {
    char *argv[] = {"/bin/sh", NULL};
    say("\nStarting installer shell. Type exit to return to the installer.\n\n");
    run_program("/bin/sh", argv);
    say("\nReturned from shell.\n");
}

static void show_installer_dashboard(void) {
    tui_clear();
    say("KIKI OS Scratch Pad CLI (safe fallback)\n\n");
    say("Install Plan: " INSTALL_PLAN_PATH "\n\n");
    say("[OK] Locale      ");
    say(selected_locale);
    say(", ");
    say(selected_keymap);
    say(", ");
    say(selected_timezone);
    say("\n");
    say("[!] Disk        auto partition: target disk, ESP + root, swap policy\n");
    say("[OK] Network   DHCP default, static available, systemd-networkd\n");
    say("[OK] Account   user: kiki, sudo enabled, root locked\n");
    say(cli_netinstall ? "[ ] Source     official online KI2 repository (verification before disk writes)\n" :
                         "[OK] Source    verified local installer media\n");
    if (selected_package_count > 0) {
        char line[96];
        size_t out = 0;
        out = append_string(line, sizeof(line), out, "[OK] Profile    ");
        out = append_string(line, sizeof(line), out, selected_package_profile);
        out = append_string(line, sizeof(line), out, ": ");
        out = append_u64(line, sizeof(line), out, (u64)selected_package_count);
        out = append_string(line, sizeof(line), out, " packages");
        append_string(line, sizeof(line), out, "\n");
        say(line);
    } else {
        say("[ ] Profile    minimal-systemd\n");
    }
    if (selected_profile_is_kubernetes()) {
        say("[OK] Runtime    ");
        say(selected_container_runtime);
        say(", swap off for Kubernetes\n");
    } else {
        say("[ ] Runtime    none\n");
    }
    say("[OK] AI         ");
    say(selected_ai_mode);
    say(kstrcmp(selected_ai_mode, "off") == 0 ? ", tty1/tty2 login shells\n" : ", tty1 AI + tty2 recovery shell, approval required\n");
    say(file_exists(INSTALL_PLAN_PATH) ? "[OK] Review     ready\n" : "[ ] Review     not ready\n");
    say("\n");
}

static int persist_install_plan_to_target(void) {
    if (!file_exists(INSTALL_PLAN_PATH)) {
        say("Required declarative install plan is missing.\n");
        return 0;
    }
    mkdir_p("/mnt/target/var/lib/ki2", 0755);
    if (copy_file(INSTALL_PLAN_PATH, TARGET_INSTALL_PLAN_PATH)) {
        say("Saved declarative install plan to /var/lib/ki2/install-plan.yaml\n");
        return 1;
    } else {
        say("Failed to save declarative install plan to target root.\n");
        return 0;
    }
}

static int finalize_target_mounts(void) {
    int ok = 1;
    ksys(SYS_sync, 0, 0, 0, 0, 0, 0);
    if (ksys(SYS_umount2, (long)"/mnt/esp", 0, 0, 0, 0, 0) < 0) {
        say("Failed to unmount the ESP. Installation is not complete.\n");
        ok = 0;
    }
    if (ksys(SYS_umount2, (long)"/mnt/target", 0, 0, 0, 0, 0) < 0) {
        say("Failed to unmount the target. Installation is not complete.\n");
        ok = 0;
    }
    return ok;
}

static int cmdline_value(const char *key, char *out, size_t out_size);

static int request_value(const char *buffer, const char *key, char *out, size_t out_size) {
    size_t key_len = kstrlen(key);
    int found = 0;
    if (!out_size) return -1;
    out[0] = 0;
    for (size_t i = 0; buffer[i];) {
        size_t line = i;
        while (buffer[i] && buffer[i] != '\n' && buffer[i] != '\r') i++;
        size_t end = i;
        while (buffer[i] == '\n' || buffer[i] == '\r') i++;
        if (end <= line + key_len || buffer[line + key_len] != '=') continue;
        size_t matched = 0;
        while (matched < key_len && buffer[line + matched] == key[matched]) matched++;
        if (matched != key_len) continue;
        if (found || end - (line + key_len + 1) >= out_size) {
            out[0] = 0;
            return -1;
        }
        size_t used = 0;
        size_t value = line + key_len + 1;
        while (value < end && used + 1 < out_size) out[used++] = buffer[value++];
        out[used] = 0;
        found = 1;
    }
    return found;
}

static int read_install_request_text(const char *path, char *buffer, size_t size) {
    size_t used = 0;
    int ok = 0;
    int fd = kopen(path, O_RDONLY);
    if (fd >= 0) {
        while (used < size) {
            long got = ksys(SYS_read, fd, (long)(buffer + used), (long)(size - used), 0, 0, 0);
            if (got == -4) continue;
            if (got < 0) goto finished;
            if (!got) break;
            for (long i = 0; i < got; i++) if (!buffer[used + (size_t)i]) goto finished;
            used += (size_t)got;
        }
        ok = used > 0 && used < size;
    }
finished:
    if (!kclose(fd)) ok = 0;
    if (ok) buffer[used] = 0;
    else for (size_t i = 0; i < size; i++) ((volatile char *)buffer)[i] = 0;
    return ok;
}

static int load_gui_install_request(struct gui_install_request *request) {
    char buffer[64 * 1024];
    char version[16];
    int fields_valid = 1;
    for (size_t i = 0; i < sizeof(*request); i++) ((char *)request)[i] = 0;
    if (!read_install_request_text(GUI_INSTALL_REQUEST_PATH, buffer, sizeof(buffer))) return 0;
    int request_fd = kopen(GUI_INSTALL_REQUEST_PATH, O_WRONLY | O_TRUNC);
    if (request_fd < 0 || !kclose(request_fd)) goto invalid_request;
    if (!request_value(buffer, "version", version, sizeof(version)) || kstrcmp(version, "2") != 0) {
        say("Unsupported graphical installer request version.\n");
        goto invalid_request;
    }
    fields_valid &= request_value(buffer, "plan", request->plan_path, sizeof(request->plan_path)) >= 0;
    fields_valid &= request_value(buffer, "source", request->source, sizeof(request->source)) >= 0;
    if (request->source[0] && kstrcmp(request->source, "local") && kstrcmp(request->source, "online")) fields_valid = 0;
    fields_valid &= request_value(buffer, "disk", request->target_disk, sizeof(request->target_disk)) >= 0;
    fields_valid &= request_value(buffer, "swap", request->swap_mode, sizeof(request->swap_mode)) >= 0;
    fields_valid &= request_value(buffer, "hostname", request->hostname, sizeof(request->hostname)) >= 0;
    fields_valid &= request_value(buffer, "user", request->admin_user, sizeof(request->admin_user)) >= 0;
    fields_valid &= request_value(buffer, "password", request->admin_password, sizeof(request->admin_password)) >= 0;
    fields_valid &= request_value(buffer, "confirmed", request->destructive_confirm, sizeof(request->destructive_confirm)) >= 0;
    fields_valid &= request_value(buffer, "locale", request->locale, sizeof(request->locale)) >= 0;
    fields_valid &= request_value(buffer, "keymap", request->keymap, sizeof(request->keymap)) >= 0;
    fields_valid &= request_value(buffer, "timezone", request->timezone, sizeof(request->timezone)) >= 0;
    fields_valid &= request_value(buffer, "network", request->network_mode, sizeof(request->network_mode)) >= 0;
    fields_valid &= request_value(buffer, "network_interface", request->network_interface, sizeof(request->network_interface)) >= 0;
    fields_valid &= request_value(buffer, "address", request->address, sizeof(request->address)) >= 0;
    fields_valid &= request_value(buffer, "gateway", request->gateway, sizeof(request->gateway)) >= 0;
    fields_valid &= request_value(buffer, "dns", request->dns, sizeof(request->dns)) >= 0;
    fields_valid &= request_value(buffer, "profile", request->profile, sizeof(request->profile)) >= 0;
    fields_valid &= request_value(buffer, "runtime", request->runtime, sizeof(request->runtime)) >= 0;
    fields_valid &= request_value(buffer, "ai", request->ai_mode, sizeof(request->ai_mode)) >= 0;
    fields_valid &= request_value(buffer, "ai_endpoint", request->ai_endpoint, sizeof(request->ai_endpoint)) >= 0;

    for (size_t i = 0; buffer[i];) {
        size_t line = i;
        while (buffer[i] && buffer[i] != '\n' && buffer[i] != '\r') i++;
        size_t end = i;
        while (buffer[i] == '\n' || buffer[i] == '\r') i++;
        if (end <= line + 8 || !starts_with(buffer + line, "package=")) continue;
        if (request->package_count >= MAX_SELECTED_PACKAGES || end - (line + 8) >= PACKAGE_NAME_LEN) {
            fields_valid = 0;
            break;
        }
        size_t used = 0;
        size_t value = line + 8;
        while (value < end && used + 1 < PACKAGE_NAME_LEN) {
            request->packages[request->package_count][used++] = buffer[value++];
        }
        request->packages[request->package_count][used] = 0;
        if (used) request->package_count++;
    }
    char expected[192];
    size_t expected_out = 0;
    expected_out = append_string(expected, sizeof(expected), expected_out, "INSTALL ");
    append_string(expected, sizeof(expected), expected_out, request->target_disk);
    for (size_t i = 0; i < sizeof(buffer); i++) ((volatile char *)buffer)[i] = 0;
    if (!fields_valid || !is_whole_disk_path(request->target_disk) || !request->profile[0] ||
        !is_valid_username(request->admin_user) || kstrlen(request->admin_password) < 8 ||
        kstrcmp(request->destructive_confirm, expected) != 0 || request->package_count == 0) {
        say("Graphical installer request is incomplete or invalid.\n");
        goto invalid_request;
    }
    return 1;
invalid_request:
    for (size_t i = 0; i < sizeof(buffer); i++) ((volatile char *)buffer)[i] = 0;
    for (size_t i = 0; i < sizeof(*request); i++) ((volatile char *)request)[i] = 0;
    return 0;
}

static void configure_gui_network(struct network_setup *network, const struct gui_install_request *request) {
    for (size_t i = 0; i < sizeof(*network); i++) ((char *)network)[i] = 0;
    copy_string(network->match_name, sizeof(network->match_name), request->network_interface[0] ? request->network_interface : "en* eth*");
    copy_string(network->address, sizeof(network->address), request->address);
    copy_string(network->gateway, sizeof(network->gateway), request->gateway);
    copy_string(network->dns, sizeof(network->dns), request->dns);
    if (kstrcmp(request->network_mode, "off") == 0) return;
    network->enabled = 1;
    if (kstrcmp(request->network_mode, "static") == 0) return;
    network->dhcp4 = 1;
    network->ipv6_ra = 1;
}

static void collect_gui_account_setup(struct account_setup *account, const struct gui_install_request *request) {
    copy_string(account->admin_user, sizeof(account->admin_user), request->admin_user);
    copy_string(account->admin_password, sizeof(account->admin_password), request->admin_password);
    account->lock_root = 1;
    say("Administrator password was read from the runtime request, which has been removed.\n");
}

static int load_verified_plan_origin(struct install_plan *plan) {
    char content[2048];
    if (!read_text_file("/run/kiki/verified-origin", content, sizeof(content))) return 0;
#define ORIGIN_FIELD(name) if (request_value(content, #name, plan->name, sizeof(plan->name)) != 1) return 0;
    ORIGIN_FIELD(channel)
    ORIGIN_FIELD(source_commit)
    ORIGIN_FIELD(source_state)
    ORIGIN_FIELD(source_archive_sha256)
    ORIGIN_FIELD(source_tree_sha256)
    ORIGIN_FIELD(input_manifest_sha256)
    ORIGIN_FIELD(repository_index_sha256)
#undef ORIGIN_FIELD
    return 1;
}

static void run_guided_package_installer_impl(int quick_mode, int unattended_mode, const struct gui_install_request *request);

static void run_guided_package_installer_with_request(int quick_mode, int unattended_mode, const struct gui_install_request *request) {
    run_guided_package_installer_impl(quick_mode, unattended_mode, request);
    if (file_exists(NETINSTALL_MEDIA)) {
        char *argv[] = {"/bin/busybox", "rm", "-rf", NETINSTALL_MEDIA, NULL};
        run_program("/bin/busybox", argv);
    }
}

static void run_guided_package_installer_impl(int quick_mode, int unattended_mode, const struct gui_install_request *gui_request) {
    char media_root[256];
    char index_path[384];
    const char *package_root = media_root;
    int online = gui_request ? kstrcmp(gui_request->source, "online") == 0 : !unattended_mode && cli_netinstall;
    char target[128];
    char esp_part[160];
    char swap_part[160];
    char root_part[160];
    char confirm[192];
    char hostname[64];
    char layout_choice[32];
    char partition_command[160];
    char cmdline_profile[96];
    char cmdline_runtime[32];
    char cmdline_target[128];
    char cmdline_hostname[64];
    char cmdline_locale[64];
    char cmdline_keymap[32];
    char cmdline_timezone[64];
    char cmdline_ai[16];
    char cmdline_ai_endpoint[256];
    struct account_setup account;
    struct network_setup network;
    int auto_layout = 1;
    int has_swap = 0;
    int boot_files_ok = 1;
    u64 esp_start = 0;
    u64 esp_sectors = 0;
    u64 swap_start = 0;
    u64 swap_sectors = 0;
    u64 root_start = 0;
    u64 root_sectors = 0;
    u64 disk_mib = 0;
    u64 mem_mib = 0;
    u64 esp_mib = 0;
    u64 swap_mib = 0;
    u64 root_mib = 0;
    target[0] = 0;
    esp_part[0] = 0;
    swap_part[0] = 0;
    root_part[0] = 0;
    partition_command[0] = 0;
    cmdline_profile[0] = 0;
    cmdline_runtime[0] = 0;
    cmdline_target[0] = 0;
    cmdline_hostname[0] = 0;
    cmdline_locale[0] = 0;
    cmdline_keymap[0] = 0;
    cmdline_timezone[0] = 0;
    cmdline_ai[0] = 0;
    cmdline_ai_endpoint[0] = 0;

    if (gui_request) {
        gui_install_active = 1;
        gui_install_succeeded = 0;
        gui_packages_installed = 0;
        gui_packages_total = 0;
        gui_current_package[0] = 0;
        write_gui_install_progress("running", 2, "설치 준비", "설치 요청과 대상 환경을 검증하고 있습니다.");
        tui_header("Graphical install handoff");
        say("The GTK installer validated the account password and destructive confirmation. Installation progress follows.\n\n");
    } else if (unattended_mode) {
        tui_header("Autoinstall");
        say("Automatic path from kernel command line: kiki.autoinstall=erase|quick-vm.\n");
        say("This mode is destructive and intended for controlled VM or lab automation.\n\n");
    } else if (quick_mode) {
        tui_header("Quick VM install");
        say("Automatic path: pick the largest VM disk, create ESP + swap + root, then install the selected package set.\n");
        say("This mode is intended for disposable VM testing.\n\n");
    } else {
        say("\nKIKI guided package installer\n");
        say("-----------------------------\n");
        say("This path formats ESP/root/swap as requested, extracts selected .ki2 packages, and installs UEFI fallback boot files.\n");
        say("BIOS/MBR bootloader installation is still a later milestone; use UEFI VMs for this guided path.\n\n");
    }

    if (!find_install_media_root(media_root, sizeof(media_root))) {
        say("Cannot find installer media.\n");
        return;
    }
    path3(index_path, sizeof(index_path), media_root, "/kiki/repo/index.x86_64.json", "");
    if (!file_exists(index_path)) {
        say("Cannot find package repository index on installer media.\n");
        return;
    }
    if (online && (!file_exists(NETINSTALL_CONFIG) || quick_mode)) {
        say("Online installation requires a Netinstall medium and guided installation.\n");
        return;
    }
    if (gui_request && !online)
        write_gui_install_progress("running", 6, "설치 미디어 확인", "로컬 패키지 저장소를 확인했습니다.");
    if (gui_request) {
        const char *runtime = kstrcmp(gui_request->runtime, "profile-default") == 0 ? "" : gui_request->runtime;
        copy_string(selected_locale, sizeof(selected_locale), gui_request->locale);
        copy_string(selected_keymap, sizeof(selected_keymap), gui_request->keymap);
        if (gui_request->timezone[0] == '/' || contains(gui_request->timezone, "..")) {
            say("Invalid graphical installer timezone.\n");
            return;
        }
        copy_string(selected_timezone, sizeof(selected_timezone), gui_request->timezone);
        if (kstrcmp(gui_request->ai_mode, "local") == 0) {
            copy_string(selected_ai_mode, sizeof(selected_ai_mode), "local");
            copy_string(selected_ai_endpoint, sizeof(selected_ai_endpoint), "http://127.0.0.1:8080/v1/chat/completions");
            copy_string(selected_ai_model, sizeof(selected_ai_model), "kiki-ops");
        } else if (kstrcmp(gui_request->ai_mode, "remote") == 0 &&
                   (starts_with(gui_request->ai_endpoint, "http://") || starts_with(gui_request->ai_endpoint, "https://")) &&
                   !contains(gui_request->ai_endpoint, "\"") && !contains(gui_request->ai_endpoint, "\\")) {
            copy_string(selected_ai_mode, sizeof(selected_ai_mode), "remote");
            copy_string(selected_ai_endpoint, sizeof(selected_ai_endpoint), gui_request->ai_endpoint);
            copy_string(selected_ai_model, sizeof(selected_ai_model), "kiki-ops");
        } else if (kstrcmp(gui_request->ai_mode, "off") == 0) {
            copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
            selected_ai_endpoint[0] = 0;
            selected_ai_model[0] = 0;
        } else {
            say("Invalid graphical installer AI configuration.\n");
            return;
        }
        if (online) {
            if ((kstrcmp(gui_request->profile, "minimal-systemd") && kstrcmp(gui_request->profile, "desktop-gnome")) ||
                (runtime[0] && kstrcmp(runtime, "none")) || kstrcmp(gui_request->ai_mode, "off")) {
                say("Online installation supports Minimal and GNOME with AI and container runtime disabled.\n");
                return;
            }
            selected_set_profile(gui_request->profile);
            selected_set_runtime("none");
        } else if (!select_named_package_profile(index_path, gui_request->profile, runtime)) return;
        /* Keep mandatory offline profile packages even with older GTK plans. */
        if (online) selected_clear();
        for (int i = 0; i < gui_request->package_count; i++) {
            if (!online && !package_exists_in_index(index_path, gui_request->packages[i])) {
                say("Graphical install plan requests a package missing from the ISO repository: ");
                say(gui_request->packages[i]);
                say("\n");
                return;
            }
            selected_add(gui_request->packages[i]);
        }
    } else if (online) {
        char profile[16];
        say("Online profile: 1) Minimal  2) GNOME [1]: ");
        if (read_line(profile, sizeof(profile)) != 0 ||
            (profile[0] && kstrcmp(profile, "1") && kstrcmp(profile, "2"))) return;
        selected_clear();
        selected_set_profile(kstrcmp(profile, "2") == 0 ? "desktop-gnome" : "minimal-systemd");
        selected_set_runtime("none");
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
        selected_ai_endpoint[0] = selected_ai_model[0] = 0;
    } else if (unattended_mode) {
        cmdline_value("kiki.profile", cmdline_profile, sizeof(cmdline_profile));
        cmdline_value("kiki.runtime", cmdline_runtime, sizeof(cmdline_runtime));
        cmdline_value("kiki.locale", cmdline_locale, sizeof(cmdline_locale));
        cmdline_value("kiki.keymap", cmdline_keymap, sizeof(cmdline_keymap));
        cmdline_value("kiki.timezone", cmdline_timezone, sizeof(cmdline_timezone));
        cmdline_value("kiki.ai", cmdline_ai, sizeof(cmdline_ai));
        cmdline_value("kiki.ai-endpoint", cmdline_ai_endpoint, sizeof(cmdline_ai_endpoint));
        if (cmdline_locale[0]) {
            copy_string(selected_locale, sizeof(selected_locale), cmdline_locale);
        }
        if (cmdline_keymap[0]) {
            copy_string(selected_keymap, sizeof(selected_keymap), cmdline_keymap);
        }
        if (cmdline_timezone[0]) {
            if (cmdline_timezone[0] == '/' || contains(cmdline_timezone, "..")) {
                say("Invalid kiki.timezone value. Use a relative IANA name such as Asia/Seoul.\n");
                return;
            }
            copy_string(selected_timezone, sizeof(selected_timezone), cmdline_timezone);
        }
        if (cmdline_ai[0]) {
            if (kstrcmp(cmdline_ai, "local") == 0) {
                copy_string(selected_ai_mode, sizeof(selected_ai_mode), "local");
                copy_string(selected_ai_endpoint, sizeof(selected_ai_endpoint), "http://127.0.0.1:8080/v1/chat/completions");
                copy_string(selected_ai_model, sizeof(selected_ai_model), "kiki-ops");
            } else if (kstrcmp(cmdline_ai, "remote") == 0) {
                if (!(starts_with(cmdline_ai_endpoint, "http://") || starts_with(cmdline_ai_endpoint, "https://")) ||
                    contains(cmdline_ai_endpoint, "\"") || contains(cmdline_ai_endpoint, "\\")) {
                    say("kiki.ai=remote requires a safe HTTP(S) kiki.ai-endpoint value.\n");
                    return;
                }
                copy_string(selected_ai_mode, sizeof(selected_ai_mode), "remote");
                copy_string(selected_ai_endpoint, sizeof(selected_ai_endpoint), cmdline_ai_endpoint);
                copy_string(selected_ai_model, sizeof(selected_ai_model), "kiki-ops");
            } else if (kstrcmp(cmdline_ai, "off") == 0) {
                copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
                selected_ai_endpoint[0] = 0;
                selected_ai_model[0] = 0;
            } else {
                say("Invalid kiki.ai value. Use local, remote, or off.\n");
                return;
            }
        }
        if (!select_named_package_profile(index_path, cmdline_profile[0] ? cmdline_profile : "minimal-systemd", cmdline_runtime)) {
            return;
        }
    } else if (selected_package_count == 0) {
        select_minimal_systemd_packages(index_path);
    }
    if (gui_request)
        write_gui_install_progress("running", 10, "프로파일 확인", "설치할 패키지와 시스템 프로파일을 확인했습니다.");
    if (!online) {
        say("Selected package install plan:\n");
        show_selected_packages();
    }

    if (!online && !quick_mode && !unattended_mode && !gui_request) {
        say("\nPartitioning mode\n");
        say("-----------------\n");
        say("1) Automatic whole-disk layout: ESP + swap + root\n");
        say("2) Manual partitions: use shell/fdisk/cfdisk first, then enter ESP/root/swap paths\n");
        say("\nSelect [1]: ");
        if (read_line(layout_choice, sizeof(layout_choice)) == 0) {
            if (!layout_choice[0] || kstrcmp(layout_choice, "1") == 0) {
                auto_layout = 1;
            } else if (kstrcmp(layout_choice, "2") == 0) {
                auto_layout = 0;
            } else if (starts_with(layout_choice, "fdisk ") || starts_with(layout_choice, "cfdisk ")) {
                auto_layout = 0;
                copy_string(partition_command, sizeof(partition_command), layout_choice);
            } else {
                say("Invalid partitioning mode. Select 1, 2, or type fdisk /dev/<disk>.\n");
                return;
            }
        } else {
            return;
        }
    } else {
        auto_layout = 1;
    }

    if (auto_layout) {
        u64 total_sectors = 0;
        list_disks();
        say("\n");
        if (gui_request) {
            copy_string(target, sizeof(target), gui_request->target_disk);
            remember_preferred_install_disk(target);
            say("Graphical installer target disk: ");
            say(target);
            say("\n");
        } else if (unattended_mode) {
            if (cmdline_value("kiki.target", cmdline_target, sizeof(cmdline_target))) {
                if (!is_whole_disk_path(cmdline_target)) {
                    say("Invalid kiki.target value. Use a whole disk such as /dev/sda.\n");
                    return;
                }
                copy_string(target, sizeof(target), cmdline_target);
            } else if (!get_default_install_disk(target, sizeof(target))) {
                say("No default install disk was found for autoinstall.\n");
                return;
            }
            remember_preferred_install_disk(target);
            say("Autoinstall target disk: ");
            say(target);
            say("\n");
        } else {
            if (!prompt_whole_disk(target, sizeof(target))) {
                return;
            }
        }
        if (!read_block_sectors(target, &total_sectors)) {
            say("Cannot read target disk size from sysfs.\n");
            return;
        }
        disk_mib = total_sectors / 2048ULL;
        mem_mib = read_mem_total_mib();
        calculate_auto_partition_layout(disk_mib, mem_mib, selected_profile_is_kubernetes(), &esp_mib, &swap_mib, &root_mib);
        if (gui_request && kstrcmp(gui_request->swap_mode, "off") == 0 && swap_mib > 0) {
            root_mib += swap_mib;
            swap_mib = 0;
        }
        if (root_mib < 2048ULL) {
            say("Target disk is too small; need at least about 3 GiB for ESP + root.\n");
            return;
        }
        has_swap = swap_mib > 0;
        partition_path(target, 1, esp_part, sizeof(esp_part));
        if (has_swap) {
            partition_path(target, 2, swap_part, sizeof(swap_part));
            partition_path(target, 3, root_part, sizeof(root_part));
        } else {
            partition_path(target, 2, root_part, sizeof(root_part));
        }
        show_auto_partition_layout(target, esp_part, swap_part, root_part, disk_mib, mem_mib, esp_mib, swap_mib, root_mib, selected_profile_is_kubernetes());
        if (gui_request)
            write_gui_install_progress("running", 15, "디스크 구성", "대상 디스크의 자동 파티션 구성을 계산했습니다.");
    } else {
        char run_shell[16];
        char manual_disk[128];
        char default_esp_part[160];
        char default_swap_part[160];
        char default_root_part[160];
        if (!verify_install_media(media_root)) return;
        list_disks();
        say("\nManual mode keeps your partition table and only formats the partitions you enter.\n");
        say("Use a GPT disk with an EFI System Partition, an ext4 root partition, and optional swap.\n");
        if (partition_command[0]) {
            say("\nRunning partition command: ");
            say(partition_command);
            say("\n");
            run_partition_command(partition_command);
        }
        if (!partition_command[0]) {
            say("Open a partitioning shell now? [y/N]: ");
            if (read_line(run_shell, sizeof(run_shell)) == 0 && (kstrcmp(run_shell, "y") == 0 || kstrcmp(run_shell, "Y") == 0)) {
                char *argv[] = {"/bin/sh", NULL};
                say("\nPartitioning shell. Use fdisk/cfdisk if available, then type exit to return.\n");
                say("Example: fdisk /dev/sda\n\n");
                run_program("/bin/sh", argv);
                say("\nReturned from shell.\n");
            }
        }
        ksys(SYS_sync, 0, 0, 0, 0, 0, 0);
        sleep_msec(400);
        detect_manual_partition_defaults(manual_disk, sizeof(manual_disk), default_esp_part, sizeof(default_esp_part), default_swap_part, sizeof(default_swap_part), default_root_part, sizeof(default_root_part));
        show_manual_partition_defaults(manual_disk, default_esp_part, default_swap_part, default_root_part);
        if (!prompt_partition_path("EFI/FAT32 partition path", "/dev/sda1", default_esp_part, esp_part, sizeof(esp_part), 1)) {
            return;
        }
        if (!prompt_partition_path("Root ext4 partition path", "/dev/sda3", default_root_part, root_part, sizeof(root_part), 1)) {
            return;
        }
        if (!prompt_partition_path("Swap partition path", "/dev/sda2", default_swap_part, swap_part, sizeof(swap_part), 0)) {
            return;
        }
        has_swap = swap_part[0] ? 1 : 0;
    }

    if (gui_request) {
        copy_string(hostname, sizeof(hostname), gui_request->hostname[0] ? gui_request->hostname : "localhost.localdomain");
        say("Hostname: ");
        say(hostname);
        say("\n");
    } else if (unattended_mode) {
        if (!cmdline_value("kiki.hostname", cmdline_hostname, sizeof(cmdline_hostname)) || !cmdline_hostname[0]) {
            copy_string(hostname, sizeof(hostname), "localhost.localdomain");
        } else {
            copy_string(hostname, sizeof(hostname), cmdline_hostname);
        }
        say("Hostname: ");
        say(hostname);
        say("\n");
    } else {
        say("Hostname [localhost.localdomain]: ");
        if (read_line(hostname, sizeof(hostname)) != 0 || !hostname[0]) {
            copy_string(hostname, sizeof(hostname), "localhost.localdomain");
        }
    }
    if (gui_request) {
        configure_gui_network(&network, gui_request);
        collect_gui_account_setup(&account, gui_request);
        if (!account.admin_password[0]) return;
    } else {
        collect_network_setup(&network, quick_mode || unattended_mode);
        if (!collect_account_setup(&account, unattended_mode)) return;
    }
    if (selected_index("kiki-gnome-desktop") >= 0)
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
    if (!online && (!ensure_selected_ai_packages(index_path) || !ensure_selected_profile_packages(index_path))) {
        return;
    }

    if (online) {
        if (kstrlen(account.admin_password) < 8) {
            say("Online installation requires an administrator password of at least 8 bytes. No disk changes started.\n");
            return;
        }
        if (!network.enabled) {
            say("Netinstall requires a wired network connection. No disk changes started.\n");
            return;
        }
        if (gui_request)
            write_gui_install_progress("running", 16, "온라인 저장소 검증", "패키지를 내려받고 서명과 SHA-256을 확인합니다.");
        if (!prepare_install_packages(media_root, selected_package_profile, network.match_name,
                                      network.dhcp4 ? "dhcp" : "static", network.address, network.gateway, network.dns)) return;
        package_root = NETINSTALL_MEDIA;
        path3(index_path, sizeof(index_path), package_root, "/kiki/repo/index.x86_64.json", "");
    } else if (!verify_install_media(media_root)) return;

    struct install_plan plan;
    build_install_plan(&plan, quick_mode, unattended_mode, auto_layout, has_swap, package_root, index_path, target, esp_part, swap_part, root_part, hostname, disk_mib, mem_mib, esp_mib, swap_mib, root_mib, &account, &network);
    plan.online = online;
    if (gui_request && !unattended_mode) copy_string(plan.frontend, sizeof(plan.frontend), request_frontend);
    if (!load_verified_plan_origin(&plan)) {
        say("Verified installer provenance is missing. No disk changes started.\n");
        return;
    }
    if (!write_install_plan_yaml(INSTALL_PLAN_PATH, &plan)) {
        say("Failed to write declarative install plan.\n");
        return;
    }
    if (gui_request)
        write_gui_install_progress("running", 18, "설치 계획", "검증된 설치 계획을 생성했습니다.");
    say("\nDeclarative install plan preview\n");
    say("--------------------------------\n");
    say("The installer will execute this plan after confirmation.\n");
    say("Password values are runtime-only and are not written to the plan file.\n\n");
    show_saved_install_plan();

    char expected[192];
    size_t out = 0;
    out = append_string(expected, sizeof(expected), out, "INSTALL ");
    append_string(expected, sizeof(expected), out, auto_layout ? target : root_part);
    if (gui_request && unattended_mode) {
        say("\nSigned cloud seed confirmed the installation target.\n");
    } else if (gui_request) {
        say("\nGraphical confirmation accepted\n");
        say("-------------------------------\n");
        say("The GTK installer confirmed: ");
        say(gui_request->destructive_confirm);
        say("\n");
    } else if (unattended_mode) {
        say("\nAutoinstall confirmation\n");
        say("------------------------\n");
        say("kiki.autoinstall requested destructive installation without console prompts.\n");
    } else if (quick_mode) {
        say("\nVM test confirmation\n");
        say("--------------------\n");
        say("This will erase and repartition ");
        say(target);
        say(". Press Enter or type yes to continue; type cancel to stop.\n> ");
        if (read_line(confirm, sizeof(confirm)) != 0) {
            return;
        }
        if (confirm[0] && kstrcmp(confirm, "y") != 0 && kstrcmp(confirm, "Y") != 0 && kstrcmp(confirm, "yes") != 0 && kstrcmp(confirm, "YES") != 0) {
            say("Install cancelled.\n");
            return;
        }
    } else if (online) {
        say("\nOnline packages are verified. To erase the selected disk, type: ");
        say(expected);
        say("\n> ");
        if (read_line(confirm, sizeof(confirm)) != 0 || kstrcmp(confirm, expected)) {
            say("Install cancelled. No disk changes started.\n");
            return;
        }
    } else {
        say("\nDestructive confirmation required.\n");
        say(auto_layout ? "The selected disk will be repartitioned and formatted.\n" : "The entered partitions will be formatted.\n");
        say("Target: ");
        say(auto_layout ? target : root_part);
        say("\nErase ALL data and start installation? [y/N]\n> ");
        if (read_line(confirm, sizeof(confirm)) != 0 ||
            (kstrcmp(confirm, "y") != 0 && kstrcmp(confirm, "Y") != 0 &&
             kstrcmp(confirm, "yes") != 0 && kstrcmp(confirm, "YES") != 0)) {
            say("Install cancelled.\n");
            return;
        }
    }

    if (auto_layout) {
        if (gui_request)
            write_gui_install_progress("running", 20, "파티션 생성", "대상 디스크에 파티션 테이블을 기록하고 있습니다.");
        say(has_swap ? "\nWriting GPT partition table: ESP + swap + ext4 root...\n" : "\nWriting GPT partition table: ESP + ext4 root (swap off)...\n");
        if (!write_guided_gpt(target, !has_swap, &esp_start, &esp_sectors, &swap_start, &swap_sectors, &root_start, &root_sectors, &disk_mib, &mem_mib, &esp_mib, &swap_mib, &root_mib)) {
            return;
        }
        has_swap = swap_sectors > 0;
        if (!has_swap) {
            swap_part[0] = 0;
        }
    }
    if (!wait_for_file(esp_part) || !wait_for_file(root_part) || (has_swap && !wait_for_file(swap_part))) {
        say("Partition device nodes did not appear. Reboot and retry if the hypervisor is slow to rescan disks.\n");
        return;
    }
    if (gui_request)
        write_gui_install_progress("running", 28, "파티션 확인", "새 파티션 장치를 확인했습니다.");
    if (gui_request)
        write_gui_install_progress("running", 30, "파일시스템 생성", "EFI, 루트 및 Swap 파일시스템을 생성하고 있습니다.");
    if (!format_esp_partition(esp_part) || (has_swap && !format_swap_partition(swap_part)) || !format_root_partition(root_part)) {
        say("Filesystem creation failed.\n");
        return;
    }
    if (gui_request)
        write_gui_install_progress("running", 40, "파일시스템 생성", "파일시스템 생성이 완료되었습니다.");

    mkdir_p("/mnt/target", 0755);
    mkdir_p("/mnt/esp", 0755);
    if (!mount_one("ext4", "/mnt/target", root_part, 0, "")) {
        say("Cannot mount target root partition.\n");
        return;
    }
    if (!mount_one("vfat", "/mnt/esp", esp_part, 0, "")) {
        say("Cannot mount EFI system partition.\n");
        ksys(SYS_umount2, (long)"/mnt/target", 0, 0, 0, 0, 0);
        return;
    }
    if (gui_request)
        write_gui_install_progress("running", 43, "대상 마운트", "설치 대상 파일시스템을 마운트했습니다.");

    if (gui_request)
        write_gui_install_progress("running", 45, "패키지 설치", "선택한 패키지 설치를 시작합니다.");
    if (!install_selected_packages_to_target(package_root, index_path, "/mnt/target", online)) {
        say("Package install failed. Target disk is partially installed.\n");
        ksys(SYS_umount2, (long)"/mnt/esp", 0, 0, 0, 0, 0);
        ksys(SYS_umount2, (long)"/mnt/target", 0, 0, 0, 0, 0);
        return;
    }
    if (gui_request)
        write_gui_install_progress("running", 82, "시스템 구성", "패키지 설치가 완료되었습니다.");
    if (!persist_install_plan_to_target()) goto target_configuration_failed;
    mkdir_p("/mnt/target/etc/ki2/trust", 0755);
    if (!copy_file(online ? NETINSTALL_KEY : "/etc/ki2/trust/installer-repo.ed25519.pub",
                   "/mnt/target/etc/ki2/trust/stage3-repo.ed25519.pub")) {
        say("Failed to install the verified repository public key.\n");
        goto target_configuration_failed;
    }
    if (!write_target_fstab_and_identity("/mnt/target", esp_part, root_part, has_swap ? swap_part : "", hostname)) {
        say("Failed to write target identity files.\n");
        goto target_configuration_failed;
    }
    if (!write_target_network_config("/mnt/target", &network)) {
        say("Failed to write target network configuration.\n");
        goto target_configuration_failed;
    }
    if (!write_target_localization_and_ai()) {
        say("Failed to write target localization or AI configuration.\n");
        goto target_configuration_failed;
    }
    if (!write_target_ld_so_config("/mnt/target")) {
        say("Failed to write target ld.so.conf.\n");
        goto target_configuration_failed;
    }
    ensure_target_baseline_layout();
    if (!refresh_target_ld_cache("/mnt/target")) {
        say("Continuing without a refreshed ld.so.cache.\n");
    }
    if (!refresh_target_gsettings_cache("/mnt/target")) goto target_configuration_failed;
    if (gui_request)
        write_gui_install_progress("running", 90, "계정 설정", "관리자 계정과 시스템 권한을 구성하고 있습니다.");
    /* A verified cloud request carries its own credentials, even without an interactive frontend. */
    if (!apply_target_account_setup("/mnt/target", &account, unattended_mode && !gui_request)) {
        say("Account setup failed. Target disk is partially installed.\n");
        ksys(SYS_umount2, (long)"/mnt/esp", 0, 0, 0, 0, 0);
        ksys(SYS_umount2, (long)"/mnt/target", 0, 0, 0, 0, 0);
        return;
    }
    if (!enable_default_systemd_units()) goto target_configuration_failed;
    if (!enable_catalog_group_units()) goto target_configuration_failed;
    if (!prepare_gnome_target()) goto target_configuration_failed;
    if (selected_profile_is_kubernetes()) {
        if (!enable_kubernetes_systemd_units()) goto target_configuration_failed;
    }
    if (gui_request)
        write_gui_install_progress("running", 95, "부트로더 설치", "UEFI 부팅 파일을 설치하고 있습니다.");
    if (!install_uefi_boot_files(media_root, "/mnt/target", "/mnt/esp", root_part)) {
        say("Boot file install failed. The root filesystem was installed but may not boot yet.\n");
        boot_files_ok = 0;
    }

    if (gui_request)
        write_gui_install_progress("running", 98, "설치 마무리", "디스크 변경 내용을 동기화하고 있습니다.");
    if (!finalize_target_mounts()) return;
    if (!boot_files_ok) return;
    say("\nGuided install finished. Remove the ISO and boot the VM in UEFI mode with Secure Boot disabled.\n");
    if (gui_request) {
        gui_install_succeeded = 1;
        write_gui_install_progress("completed", 100, "설치 완료", "설치가 완료되었습니다. 확인 후 재부팅할 수 있습니다.");
    }
    if (quick_mode) {
        say("Return to the TUI and choose Reboot when you are ready.\n");
    }
    return;

target_configuration_failed:
    say("Required system configuration failed. Target disk is partially installed.\n");
    ksys(SYS_sync, 0, 0, 0, 0, 0, 0);
    ksys(SYS_umount2, (long)"/mnt/esp", 0, 0, 0, 0, 0);
    ksys(SYS_umount2, (long)"/mnt/target", 0, 0, 0, 0, 0);
}

static void run_guided_package_installer(int quick_mode, int unattended_mode) {
    run_guided_package_installer_with_request(quick_mode, unattended_mode, NULL);
}

static void run_image_installer(void) {
    char image_path[256];
    char target[128];
    char confirm[192];

    say("\nKIKI legacy stage-1 image writer\n");
    say("--------------------------------\n");
    if (selected_package_count == 0) {
        char index_path[384];
        index_path[0] = 0;
        if (find_package_index_path(index_path, sizeof(index_path))) {
            select_minimal_systemd_packages(index_path);
        }
    }
    say("Selected package install plan:\n");
    show_selected_packages();
    say("\nThis legacy path writes the bundled bootable KIKI stage-1 disk image to a VM disk.\n");
    say("The media also carries the selected ki2 package repository for follow-up package installation.\n");
    say("It will erase the selected target disk completely.\n\n");
    if (!find_install_image(image_path, sizeof(image_path))) {
        say("Cannot find /install/kiki-stage1.img on initramfs or installer media.\n");
        say("The ISO may be incomplete or the kernel may not include ISO/CD-ROM support.\n");
        return;
    }
    list_disks();
    say("\nTarget disk path, for example /dev/vda or /dev/sda: ");
    if (read_line(target, sizeof(target)) != 0 || !is_whole_disk_path(target)) {
        say("Invalid target disk. Enter a whole disk such as /dev/sda, not a partition such as /dev/sda1.\n");
        return;
    }

    char expected[192];
    size_t out = 0;
    out = append_string(expected, sizeof(expected), out, "ERASE ");
    append_string(expected, sizeof(expected), out, target);
    say("\nDestructive confirmation required.\n");
    say("Type exactly: ");
    say(expected);
    say("\n> ");
    if (read_line(confirm, sizeof(confirm)) != 0 || kstrcmp(confirm, expected) != 0) {
        say("Confirmation did not match. Install cancelled.\n");
        return;
    }

    say("\nWriting KIKI stage-1 disk image to target disk...\n");
    if (copy_image_to_disk(image_path, target) == 0) {
        say("\nInstall finished. Remove the ISO and boot the VM from the target disk.\n");
    } else {
        say("\nInstall failed. The target disk may be partially written.\n");
    }
}

static void poweroff_now(void) {
    ksys(SYS_sync, 0, 0, 0, 0, 0, 0);
    ksys(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_POWER_OFF, 0, 0, 0);
    for (;;) {
        ksys(SYS_pause, 0, 0, 0, 0, 0, 0);
    }
}

static void reboot_now(void) {
    ksys(SYS_sync, 0, 0, 0, 0, 0, 0);
    ksys(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2, LINUX_REBOOT_CMD_RESTART, 0, 0, 0);
    for (;;) {
        ksys(SYS_pause, 0, 0, 0, 0, 0, 0);
    }
}

static int cmdline_value(const char *key, char *out, size_t out_size) {
    char buffer[1024];
    if (!read_text_file("/proc/cmdline", buffer, sizeof(buffer))) {
        return 0;
    }
    size_t key_len = kstrlen(key);
    for (size_t i = 0; buffer[i]; i++) {
        if (i > 0 && buffer[i - 1] != ' ') {
            continue;
        }
        size_t k = 0;
        while (key[k] && buffer[i + k] == key[k]) {
            k++;
        }
        if (k == key_len && buffer[i + k] == '=') {
            size_t pos = i + k + 1;
            size_t used = 0;
            while (buffer[pos] && buffer[pos] != ' ' && used + 1 < out_size) {
                out[used++] = buffer[pos++];
            }
            out[used] = 0;
            return used > 0;
        }
    }
    return 0;
}

static int maybe_run_cmdline_autoinstall(void) {
    char mode[32];
    if (!cmdline_value("kiki.autoinstall", mode, sizeof(mode))) {
        return 0;
    }
#ifdef KIKI_LAB_INSTALL
    if (kstrcmp(mode, "erase") == 0 || kstrcmp(mode, "quick-vm") == 0 || kstrcmp(mode, "yes") == 0 || kstrcmp(mode, "1") == 0) {
        run_guided_package_installer(1, 1);
        return 1;
    }
    say("Ignoring unknown kiki.autoinstall value. Use erase or quick-vm.\n");
#else
    say("Lab autoinstall is unavailable on this media.\n");
#endif
    return 0;
}

static int restore_install_console(int saved[2]) {
    int ok = 1;
    for (int i = 0; i < 2; i++) {
        if (saved[i] < 0) continue;
        if (ksys(SYS_dup2, saved[i], i + 1, 0, 0, 0, 0) < 0) ok = 0;
        if (!kclose(saved[i])) ok = 0;
        saved[i] = -1;
    }
    return ok;
}

static int start_install_log(const char *path, int saved[2]) {
    saved[0] = saved[1] = -1;
    saved[0] = (int)ksys(SYS_dup, STDOUT_FILENO, 0, 0, 0, 0, 0);
    if (saved[0] < 0) return 0;
    saved[1] = (int)ksys(SYS_dup, STDERR_FILENO, 0, 0, 0, 0, 0);
    if (saved[1] < 0) {
        restore_install_console(saved);
        return 0;
    }
    int fd = kopen_mode(path, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (fd < 0) {
        restore_install_console(saved);
        return 0;
    }
    int ok = ksys(SYS_dup2, fd, STDOUT_FILENO, 0, 0, 0, 0) >= 0;
    if (ok && ksys(SYS_dup2, fd, STDERR_FILENO, 0, 0, 0, 0) < 0) ok = 0;
    if (!kclose(fd)) ok = 0;
    if (!ok) restore_install_console(saved);
    return ok;
}

static int start_diagnostic_console(void) {
    char enabled[8];
    if (!cmdline_value("kiki.diag", enabled, sizeof(enabled)) || kstrcmp(enabled, "1") != 0)
        return 0;
    long pid = ksys(SYS_fork, 0, 0, 0, 0, 0, 0);
    if (pid != 0) return pid > 0;
    if (ksys(SYS_setsid, 0, 0, 0, 0, 0, 0) >= 0) {
        int fd = kopen_mode("/dev/tty2", O_RDWR, 0);
        if (fd >= 0 && ksys(SYS_ioctl, fd, 0x540e /* TIOCSCTTY */, 0, 0, 0, 0) >= 0) {
            for (int i = 0; i < 3; i++) ksys(SYS_dup2, fd, i, 0, 0, 0, 0);
            if (fd > 2) ksys(SYS_close, fd, 0, 0, 0, 0, 0);
            char *args[] = {"/bin/busybox", "sh", "-i", NULL};
            char *env[] = {"PATH=/bin:/sbin:/usr/bin:/usr/sbin", "HOME=/root", "TERM=linux",
                           "PS1=kiki-diag # ", NULL};
            const char banner[] = "KIKI installer diagnostic console (root)\nCtrl+Alt+F1: installer\n";
            ksys(SYS_write, 1, (long)banner, sizeof(banner) - 1, 0, 0, 0);
            write_text_file_mode("/run/kiki/diagnostic-console", "tty2\n", 0600);
            ksys(SYS_execve, (long)args[0], (long)args, (long)env, 0, 0, 0);
        }
    }
    ksys(SYS_exit, 1, 0, 0, 0, 0, 0);
    return 0;
}

static int try_graphical_installer(void) {
    char ui[16];
    if (!cmdline_value("kiki.ui", ui, sizeof(ui)) || kstrcmp(ui, "gui") != 0) {
        return 0;
    }
    say("Graphical installer requested by the bootloader.\n");
    if (!file_exists("/usr/bin/kiki-installer-gtk")) {
        say("GTK installer is not present in this initramfs; falling back to the TUI.\n");
        return 0;
    }
    if (!file_exists("/usr/bin/kiki-installer-tui")) {
        say("Shared InstallPlan generator is missing; falling back to the TUI.\n");
        return 0;
    }
    if (!file_exists("/usr/bin/cage")) {
        say("Wayland kiosk compositor is missing; falling back to the TUI.\n");
        return 0;
    }
    mkdir_p("/run/kiki-wayland", 0700);
    mkdir_p("/run/kiki", 0755);
    mkdir_p("/run/udev", 0755);
    mkdir_p("/root", 0700);
    char *mdev_argv[] = {"/sbin/mdev", "-s", NULL};
    run_program("/sbin/mdev", mdev_argv);
    if (file_exists("/usr/lib/systemd/systemd-udevd") && file_exists("/usr/bin/udevadm")) {
        char *udevd_argv[] = {
            "/usr/lib/systemd/systemd-udevd",
            "--daemon",
            "--resolve-names=never",
            NULL,
        };
        if (run_program("/usr/lib/systemd/systemd-udevd", udevd_argv) == 0) {
            char *trigger_subsystems_argv[] = {
                "/usr/bin/udevadm", "trigger", "--type=subsystems", "--action=add", NULL,
            };
            char *trigger_devices_argv[] = {
                "/usr/bin/udevadm", "trigger", "--type=devices", "--action=add", NULL,
            };
            char *settle_argv[] = {"/usr/bin/udevadm", "settle", "--timeout=8", NULL};
            run_program("/usr/bin/udevadm", trigger_subsystems_argv);
            run_program("/usr/bin/udevadm", trigger_devices_argv);
            run_program("/usr/bin/udevadm", settle_argv);
        } else {
            say("udevd could not start; Cage will use the existing device nodes.\n");
        }
    } else {
        say("udev runtime is unavailable; Cage will use the existing device nodes.\n");
    }
    char planner_media_root[256];
    if (!find_install_media_root(planner_media_root, sizeof(planner_media_root))) {
        say("Cannot mount local media for the graphical planner; falling back to the TUI.\n");
        return 0;
    }
    if (file_exists("/sys/firmware/efi"))
        mount_one("efivarfs", "/sys/firmware/efi/efivars", "efivarfs", MS_RDONLY, "");
    remove_file("/run/kiki/installer-index-status");
    char *probe[] = {"/usr/bin/python3", "-B", "/usr/lib/kiki-installer/ki2media.py",
                     "inspect-installer-index", planner_media_root, NULL};
    run_program("/usr/bin/python3", probe);
    char *argv[] = {"/usr/bin/cage", "--", "/usr/bin/kiki-installer-gtk", NULL};
    char *diagnostic_argv[] = {"/usr/bin/cage", "-s", "--", "/usr/bin/kiki-installer-gtk", NULL};
    int diagnostic = start_diagnostic_console();
    remove_file(GUI_INSTALL_REQUEST_PATH);
    remove_file(GUI_INSTALL_PROGRESS_PATH);
    remove_file(GUI_INSTALL_PROGRESS_TMP_PATH);
    remove_file(GUI_REBOOT_REQUEST_PATH);
    say("Starting GTK installer with the cage Wayland compositor.\n");
    long gui_pid = spawn_graphical_program("/usr/bin/cage", diagnostic ? diagnostic_argv : argv);
    if (gui_pid < 0) return 0;

    int status = 0;
    for (;;) {
        if (file_exists(GUI_INSTALL_REQUEST_PATH)) break;
        int child_state = poll_graphical_program(gui_pid, &status);
        if (child_state != 0) {
            say("Graphical installer exited with status ");
            char status_line[32];
            size_t out = 0;
            out = append_u64(status_line, sizeof(status_line), out, (u64)status);
            append_string(status_line, sizeof(status_line), out, "; returning to the TUI.\n");
            say(status_line);
            if (status != 0) {
                show_file("GUI failure log", "/run/kiki/gui-installer.log");
                say("The fallback TUI uses ASCII because the Linux kernel VT has no Korean glyph renderer.\n");
                sleep_msec(2500);
            }
            return 1;
        }
        sleep_msec(100);
    }

process_graphical_request:;
    struct gui_install_request request;
    gui_install_active = 1;
    gui_install_succeeded = 0;
    gui_packages_installed = 0;
    gui_packages_total = 0;
    gui_current_package[0] = 0;
    write_gui_install_progress("running", 1, "설치 요청 확인", "설치 요청을 안전하게 읽고 있습니다.");
    say("GTK requested installation; keeping the graphical progress screen active.\n");
    int saved_console[2];
    int logging = start_install_log("/run/kiki/gui-install-backend.log", saved_console);
    if (!logging) {
        remove_file(GUI_INSTALL_REQUEST_PATH);
        write_gui_install_progress("failed", 1, "로그 준비 실패", "설치 로그를 열거나 연결할 수 없어 디스크 설치를 시작하지 않았습니다.");
    } else if (!load_gui_install_request(&request)) {
        say("Cannot load the graphical install request.\n");
        write_gui_install_progress("failed", 1, "설치 요청 오류", "설치 요청을 읽거나 검증할 수 없습니다.");
    } else {
        request_frontend = "gtk";
        run_guided_package_installer_with_request(0, 0, &request);
        if (!gui_install_succeeded && !gui_failure_reported) {
            write_gui_install_progress("failed", gui_install_last_percent, "설치 실패",
                                       "설치 중 오류가 발생했습니다. 복구 콘솔에서 /run/kiki/gui-install-backend.log를 확인하세요.");
        }
    }

    if (logging && !restore_install_console(saved_console))
        say("Warning: could not fully restore installer console output.\n");

    /* Do not retain the plaintext request during the potentially unlimited
       graphical completion/reboot wait. Also clear failed parse remnants. */
    for (size_t i = 0; i < sizeof(request); i++) ((volatile char *)&request)[i] = 0;

    int allow_network_retry = !gui_install_succeeded && gui_failure_reported &&
        gui_install_last_percent == 16 && file_exists("/run/kiki/netinstall-error");
    for (;;) {
        if (allow_network_retry && file_exists(GUI_INSTALL_REQUEST_PATH)) goto process_graphical_request;
        if (gui_install_succeeded && file_exists(GUI_REBOOT_REQUEST_PATH)) {
            write_gui_install_progress("rebooting", 100, "재부팅", "사용자 확인을 받았습니다. 시스템을 재부팅합니다.");
            say("Graphical installer received explicit reboot confirmation.\n");
            sleep_msec(500);
            reboot_now();
        }
        int child_state = poll_graphical_program(gui_pid, &status);
        if (child_state != 0) {
            say(gui_install_succeeded
                    ? "Graphical installer closed after installation; reboot was not requested.\n"
                    : "Graphical installer closed after reporting an installation failure.\n");
            return 2;
        }
        sleep_msec(100);
    }
}

static int try_fullscreen_tui_installer(void) {
    char ui[16];
    if (!cmdline_value("kiki.ui", ui, sizeof(ui))) {
        return 0;
    }
    if (kstrcmp(ui, "gui") != 0 && kstrcmp(ui, "tui") != 0) {
        return 0;
    }
    if (!file_exists("/usr/bin/kiki-installer-tui")) {
        say("Full-screen TUI is not present in this initramfs; falling back to the CLI.\n");
        return 0;
    }
    char planner_media_root[256];
    if (!find_install_media_root(planner_media_root, sizeof(planner_media_root))) {
        say("Cannot mount local media for the TUI planner; falling back to the CLI.\n");
        return 0;
    }
    char *verify_argv[] = {
        "/usr/bin/python3", "-B", "/usr/lib/kiki-installer/ki2media.py",
        "--media-root", planner_media_root,
        "--public-key", "/etc/ki2/trust/installer-repo.ed25519.pub", NULL,
    };
    say("Checking the attached installation media...\n");
    int trusted = run_program("/usr/bin/python3", verify_argv) == 0;
    char *argv[] = {
        "/usr/bin/kiki-installer-tui",
        "--fullscreen",
        "--ascii",
        "--source-location", planner_media_root,
        "--media-trust", trusted ? "verified" : "failed",
        "--plan",
        "/run/kiki/install-plan.yaml",
        NULL,
    };
    mkdir_p("/run/kiki", 0755);
    say("Starting the full-screen installer TUI. Press c or q to enter the CLI fallback.\n");
    remove_file(GUI_INSTALL_REQUEST_PATH);
    remove_file(GUI_INSTALL_PROGRESS_PATH);
    remove_file(GUI_REBOOT_REQUEST_PATH);
    remove_file("/run/kiki/tui-backend.ready");
    if (trusted && !write_text_file_mode("/run/kiki/tui-backend.ready", "ready\n", 0600)) return 0;
    long tui_pid = ksys(SYS_fork, 0, 0, 0, 0, 0, 0);
    if (tui_pid < 0) {
        remove_file("/run/kiki/tui-backend.ready");
        return 0;
    }
    if (tui_pid == 0) {
        int code = run_program("/usr/bin/kiki-installer-tui", argv);
        ksys(SYS_exit, code, 0, 0, 0, 0, 0);
        for (;;) sleep_msec(1000);
    }
    int status = 0;
    int handled = 0;
    for (;;) {
        if (poll_graphical_program(tui_pid, &status) != 0) break;
        if (!handled && file_exists(GUI_INSTALL_REQUEST_PATH)) {
            handled = 1;
            struct gui_install_request request;
            gui_install_active = 1;
            gui_install_succeeded = 0;
            gui_install_last_percent = 1;
            int saved_console[2];
            if (!start_install_log("/run/kiki/tui-install.log", saved_console)) {
                remove_file(GUI_INSTALL_REQUEST_PATH);
                write_gui_install_progress("failed", 1, "Log error", "Cannot open installer log or terminal.");
            } else {
                if (load_gui_install_request(&request)) {
                    request_frontend = "tui";
                    run_guided_package_installer_with_request(0, 0, &request);
                }
                for (size_t i = 0; i < sizeof(request); i++) ((volatile char *)&request)[i] = 0;
                if (!gui_install_succeeded && !gui_failure_reported)
                    write_gui_install_progress("failed", gui_install_last_percent, "Install failed", "See /run/kiki/tui-install.log");
                if (!restore_install_console(saved_console))
                    say("Warning: could not fully restore installer console output.\n");
            }
        }
        if (handled && gui_install_succeeded && file_exists(GUI_REBOOT_REQUEST_PATH)) reboot_now();
        sleep_msec(100);
    }
    remove_file("/run/kiki/tui-backend.ready");
    remove_file(GUI_INSTALL_REQUEST_PATH);
    gui_install_active = 0;
    say("Full-screen TUI exited with status ");
    char status_line[32];
    size_t out = 0;
    out = append_u64(status_line, sizeof(status_line), out, (u64)status);
    append_string(status_line, sizeof(status_line), out, "; entering the CLI fallback.\n");
    say(status_line);
    return 1;
}

static int handoff_to_installed_system(void) {
    char rootdev[160];
    if (!cmdline_value("root", rootdev, sizeof(rootdev))) {
        say("No root= kernel argument found; staying in stage-1 prompt.\n");
        return 0;
    }
    say("Mounting installed root: ");
    say(rootdev);
    say("\n");
    mkdir_p("/sysroot", 0755);
    if (!mount_one("ext4", "/sysroot", rootdev, 0, "")) {
        say("Cannot mount installed root. Staying in stage-1 prompt.\n");
        return 0;
    }
    mkdir_p("/sysroot/dev", 0755);
    mkdir_p("/sysroot/proc", 0755);
    mkdir_p("/sysroot/sys", 0755);
    mkdir_p("/sysroot/run", 0755);
    mkdir_p("/sysroot/tmp", 01777);
    if (!mount_one("devtmpfs", "/sysroot/dev", "devtmpfs", 0, "mode=0755") ||
        !mount_one("proc", "/sysroot/proc", "proc", 0, "") ||
        !mount_one("sysfs", "/sysroot/sys", "sysfs", 0, "") ||
        !mount_one("tmpfs", "/sysroot/run", "tmpfs", 0, "mode=0755")) {
        say("Cannot prepare installed system API filesystems.\n");
        return 0;
    }

    say("Switching to installed systemd PID 1...\n");
    /* A chroot alone leaves PID 1 below the mount namespace's real root.
       Linux then rejects CLONE_NEWUSER, breaking PrivateUsers sandboxes.
       Move the mounted root over / before changing the process root, as in
       switch_root. No service sandbox options need to be relaxed. */
    if (ksys(SYS_chdir, (long)"/sysroot", 0, 0, 0, 0, 0) < 0 ||
        ksys(SYS_mount, 0, (long)"/", 0, MS_REC | MS_PRIVATE, 0, 0) < 0 ||
        ksys(SYS_mount, (long)".", (long)"/", 0, MS_MOVE, 0, 0) < 0 ||
        ksys(SYS_chroot, (long)".", 0, 0, 0, 0, 0) < 0 ||
        ksys(SYS_chdir, (long)"/", 0, 0, 0, 0, 0) < 0) {
        say("Cannot switch to the installed root mount.\n");
        return 0;
    }
    char *argv_systemd[] = {"/usr/lib/systemd/systemd", NULL};
    char *argv_init[] = {"/usr/sbin/init", NULL};
    static char *envp[] = {
        "PATH=/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME=/",
        "TERM=linux",
        NULL,
    };
    if (file_exists("/usr/lib/systemd/systemd")) {
        ksys(SYS_execve, (long)"/usr/lib/systemd/systemd", (long)argv_systemd, (long)envp, 0, 0, 0);
    }
    ksys(SYS_execve, (long)"/usr/sbin/init", (long)argv_init, (long)envp, 0, 0, 0);
    say("Could not exec installed systemd/init. PID 1 fallback prompt will continue.\n");
    return 0;
}

static void installer_cli_menu(void) {
    char choice[16];
    char index_path[384];
    if (kstrcmp(selected_ai_mode, "local") == 0 &&
        find_package_index_path(index_path, sizeof(index_path)) &&
        (!package_exists_in_index(index_path, "kiki-ai-console") ||
         !package_exists_in_index(index_path, "kiki-kmscon") ||
         !package_exists_in_index(index_path, "llama-cpp"))) {
        copy_string(selected_ai_mode, sizeof(selected_ai_mode), "off");
        selected_ai_endpoint[0] = selected_ai_model[0] = 0;
        apply_ai_to_selected_packages();
    }
    for (;;) {
        show_installer_dashboard();
        say("1) Language / keyboard / timezone\n");
        say("2) Disk\n");
        say("3) Network\n");
        say("4) Account\n");
        say("5) Package source / trust\n");
        say("6) Profile\n");
        say("7) Runtime\n");
        say("8) AI management console\n");
        say("9) Review install plan\n");
        say("10) Start install\n");
        say("s) Shell\n");
        say("q) Power off\n");
        say("\nSelect: ");
        if (read_line(choice, sizeof(choice)) != 0) {
            continue;
        }
        if (kstrcmp(choice, "1") == 0) {
            localization_menu();
        } else if (kstrcmp(choice, "2") == 0) {
            disk_menu();
        } else if (kstrcmp(choice, "3") == 0) {
            tui_header("Network");
            show_network_tools();
            tui_wait();
        } else if (kstrcmp(choice, "4") == 0) {
            tui_header("Account");
            show_account_status();
            tui_wait();
        } else if (kstrcmp(choice, "5") == 0) {
            source_trust_menu();
        } else if (kstrcmp(choice, "6") == 0) {
            package_selection_menu();
        } else if (kstrcmp(choice, "7") == 0) {
            runtime_menu();
        } else if (kstrcmp(choice, "8") == 0) {
            ai_menu();
        } else if (kstrcmp(choice, "9") == 0) {
            tui_header("Install plan");
            show_saved_install_plan();
            tui_wait();
        } else if (kstrcmp(choice, "10") == 0) {
            run_guided_package_installer(0, 0);
            tui_wait();
        } else if (kstrcmp(choice, "s") == 0 || kstrcmp(choice, "S") == 0) {
            run_installer_shell();
            tui_wait();
        } else if (kstrcmp(choice, "q") == 0 || kstrcmp(choice, "Q") == 0 || kstrcmp(choice, "0") == 0) {
            poweroff_now();
        } else if (kstrcmp(choice, "x") == 0 || kstrcmp(choice, "X") == 0) {
            run_guided_package_installer(1, 0);
            tui_wait();
        } else if (kstrcmp(choice, "r") == 0 || kstrcmp(choice, "R") == 0) {
            reboot_now();
        } else {
            say("Unknown selection.\n");
            tui_wait();
        }
    }
}

static void installed_prompt(void) {
    char command[96];
    say("\nKIKI stage-1 prompt ready. Type 'help' for commands.\n\n");
    for (;;) {
        say("kiki# ");
        if (read_line(command, sizeof(command)) != 0) {
            say("\n");
            continue;
        }
        if (command[0] == 0) {
            continue;
        }
        if (kstrcmp(command, "help") == 0 || kstrcmp(command, "?") == 0) {
            prompt_help();
        } else if (kstrcmp(command, "status") == 0) {
            smoke_status();
            show_cmdline();
        } else if (kstrcmp(command, "services") == 0) {
            show_services();
        } else if (kstrcmp(command, "packages") == 0 || kstrcmp(command, "package") == 0 || kstrcmp(command, "bos") == 0) {
            show_package_media();
        } else if (kstrcmp(command, "plan") == 0 || kstrcmp(command, "install-plan") == 0) {
            show_file("install-plan", "/var/lib/ki2/install-plan.yaml");
        } else if (kstrcmp(command, "network") == 0 || kstrcmp(command, "net") == 0) {
            show_network_tools();
        } else if (kstrcmp(command, "disk") == 0 || kstrcmp(command, "disks") == 0) {
            show_disk_tools();
        } else if (kstrcmp(command, "lsblk") == 0 || kstrcmp(command, "disks") == 0) {
            list_disks();
        } else if (kstrcmp(command, "mounts") == 0) {
            show_file("mounts", "/proc/mounts");
        } else if (kstrcmp(command, "cmdline") == 0) {
            show_cmdline();
        } else if (kstrcmp(command, "os") == 0) {
            show_file("os-release", "/etc/os-release");
        } else if (kstrcmp(command, "uptime") == 0) {
            show_file("uptime", "/proc/uptime");
        } else if (kstrcmp(command, "clear") == 0) {
            logo();
        } else if (kstrcmp(command, "poweroff") == 0 || kstrcmp(command, "halt") == 0) {
            poweroff_now();
        } else if (kstrcmp(command, "reboot") == 0) {
            reboot_now();
        } else if (kstrcmp(command, "exit") == 0 || kstrcmp(command, "logout") == 0) {
            say("PID 1 cannot exit here. Use 'poweroff' or 'reboot'.\n");
        } else {
            say("Unknown command. Type 'help'.\n");
        }
    }
}

static int kmain(void) {
    ksys(SYS_setsid, 0, 0, 0, 0, 0, 0);
    setup_mounts();
    logo();
    show_services();
    smoke_status();
    show_cmdline();

#ifdef KIKI_ENABLE_INSTALLER
    if (!maybe_run_cmdline_autoinstall()) {
        int graphical_status = try_graphical_installer();
        if (graphical_status != 2) {
            try_fullscreen_tui_installer();
        }
    }
    installer_cli_menu();
#elif defined(KIKI_INSTALLED_STAGE1)
    handoff_to_installed_system();
    installed_prompt();
#else
    say("\nThe VM will stay here for inspection. Power it off from the hypervisor.\n");
    for (;;) {
        ksys(SYS_pause, 0, 0, 0, 0, 0, 0);
    }
#endif
    return 0;
}

void _start(void) {
    int rc = kmain();
    ksys(SYS_exit, rc, 0, 0, 0, 0, 0);
    for (;;) {
    }
}
"""

import ki2installcatalog
INIT_C = INIT_C.replace("/* KIKI_SHARED_PACKAGE_CATALOG */", ki2installcatalog.backend_c())



class BootIsoError(RuntimeError):
    pass


def default_repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def safe_filename_component(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in value.strip())
    cleaned = cleaned.strip("-_")
    return cleaned or "unknown"


def git_output(repo_root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        return None
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def format_iso_build_stamp(build_date: str, revision: str) -> str:
    clean_date = "".join(ch for ch in build_date if ch.isdigit())[:8] or "00000000"
    clean_revision = "".join(ch for ch in revision if ch.isalnum() or ch in ("-", "_")) or "revunknown"
    if not clean_revision.startswith("rev"):
        clean_revision = f"rev{clean_revision}"
    return f"{clean_date}-{clean_revision}"


def iso_build_info(repo_root: Path, build_inputs: Path | None = None) -> dict[str, Any]:
    build_date = os.environ.get("KIKI_ISO_DATE") or dt.datetime.now().strftime("%Y%m%d")
    revision = os.environ.get("KIKI_ISO_REV") or git_output(repo_root, "rev-list", "--count", "HEAD") or "unknown"
    commit = git_output(repo_root, "rev-parse", "HEAD") or "unknown"
    if git_output(repo_root, "rev-parse", "--show-toplevel") != str(repo_root):
        commit = "unknown"
    status = git_output(repo_root, "status", "--porcelain")
    stamp = format_iso_build_stamp(build_date, revision)
    if status:
        stamp = f"{stamp}-dirty-{safe_filename_component(commit)}"
    info = {
        "date": build_date,
        "revision": f"rev{revision}" if not str(revision).startswith("rev") else str(revision),
        "commit": commit,
        "dirty": bool(status),
        "stamp": stamp,
    }
    if build_inputs is not None:
        import ki2provenance
        try:
            info.update(ki2provenance.load_build_inputs(repo_root, build_inputs))
        except (ValueError, OSError, KeyError) as exc:
            raise BootIsoError(str(exc)) from exc
        info['stamp'] = format_iso_build_stamp(build_date, revision) + ('-dirty-' if info['dirty'] else '-') + info['commit'][:12]
    return info


def read_repo_channel(repo_dir: Path, arch: str) -> str | None:
    metadata = repo_dir / f"metadata.{arch}.json"
    if not metadata.exists():
        return None
    try:
        data = json.loads(metadata.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    channel = str(data.get("channel") or "").strip()
    return channel or None


def profile_release_name(profile: str) -> str:
    if profile == "bootstrap-stage1":
        return DEFAULT_STAGE1_RELEASE
    return profile


def iso_release_name(repo_dir: Path, arch: str, profile: str, override: str | None = None) -> str:
    if override:
        return safe_filename_component(override)
    return safe_filename_component(read_repo_channel(repo_dir, arch) or profile_release_name(profile))


def default_iso_output(
    repo_root: Path,
    release_name: str,
    suffix: str,
    arch: str,
    build_info: dict[str, Any],
) -> Path:
    return repo_root / "dist" / "iso" / f"kiki-{release_name}-{suffix}-{arch}-{build_info['stamp']}.iso"


def copytree_contents(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for child in sorted(source.iterdir()):
        dest = target / child.name
        if child.is_dir():
            shutil.copytree(child, dest, dirs_exist_ok=True)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(child, dest)


def read_repo_index(repo_dir: Path, arch: str) -> dict[str, Any]:
    index = repo_dir / f"index.{arch}.json"
    if not index.exists():
        return {"packages": []}
    return json.loads(index.read_text(encoding="utf-8"))


def copy_package_payloads(repo_dir: Path, packages_dir: Path | None, target: Path, arch: str) -> dict[str, Any]:
    if packages_dir is None or not packages_dir.exists():
        return {
            "path": None,
            "copied": 0,
            "missing": [],
            "total_size": 0,
        }

    index = read_repo_index(repo_dir, arch)
    package_entries = index.get("packages", [])
    target.mkdir(parents=True, exist_ok=True)
    copied = 0
    total_size = 0
    missing: list[str] = []
    seen: set[str] = set()
    for item in package_entries:
        if not isinstance(item, dict):
            raise BootIsoError("invalid package index entry")
        filename = item.get("file")
        if (not isinstance(filename, str) or not filename.endswith(".ki2")
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*", filename)
                or filename in seen):
            raise BootIsoError(f"invalid or duplicate package filename: {filename!r}")
        seen.add(filename)
        expected_hash = item.get("sha256")
        expected_size = item.get("size")
        if not isinstance(expected_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
            raise BootIsoError(f"missing or invalid package sha256: {filename}")
        if type(expected_size) is not int or expected_size <= 0:
            raise BootIsoError(f"missing or invalid package size: {filename}")
        source = packages_dir / filename
        if not source.is_file() or source.is_symlink():
            raise BootIsoError(f"package payload missing or not a regular file: {filename}")
        if source.stat().st_size != expected_size or sha256_file(source) != expected_hash:
            raise BootIsoError(f"package payload integrity mismatch: {filename}")
        shutil.copy2(source, target / filename)
        if (target / filename).stat().st_size != expected_size or sha256_file(target / filename) != expected_hash:
            raise BootIsoError(f"copied package payload integrity mismatch: {filename}")
        copied += 1
        total_size += source.stat().st_size

    manifest = {
        "schema": "ki2-package-media-v1",
        "arch": arch,
        "copied": copied,
        "missing": missing,
        "total_size": total_size,
        "path": f"kiki/packages/{arch}",
    }
    (target / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def write_rootfs_tar(rootfs_dir: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(output, "w:gz") as tar:
        for path in sorted(rootfs_dir.rglob("*")):
            rel = path.relative_to(rootfs_dir).as_posix()
            tar.add(path, arcname=rel, recursive=False)


def read_package_manifest(package: Path) -> dict[str, Any]:
    with tarfile.open(package, "r:gz") as tar:
        member = tar.getmember("manifest.json")
        handle = tar.extractfile(member)
        if handle is None:
            raise BootIsoError(f"package manifest is unreadable: {package}")
        return json.loads(handle.read().decode("utf-8"))


def latest_package(packages_dir: Path, name: str) -> Path:
    # Require a numeric version immediately after the exact package name.
    # A prefix glob for python otherwise selects python-setuptools.
    pattern = re.compile(re.escape(name) + r"-([0-9][^-]*)-([0-9]+)\.[^.]+\.ki2$")
    matches = [path for path in packages_dir.glob(f"{name}-*.ki2") if pattern.fullmatch(path.name)]
    def version_key(path):
        match = pattern.fullmatch(path.name)
        parts = tuple((1, int(part)) if part.isdigit() else (0, part)
                      for part in re.split(r"([0-9]+)", match.group(1)))
        return parts, int(match.group(2))
    matches.sort(key=version_key)
    if not matches:
        raise BootIsoError(f"installer runtime package not found: {name}")
    return matches[-1]


def verify_installer_default_packages(repo_dir: Path, arch: str, profile: str = "server-core") -> dict:
    """Validate the selected profile; record unavailable optional configurations."""
    import ki2installcatalog
    index = json.loads((repo_dir / f"index.{arch}.json").read_text(encoding="utf-8"))
    catalog = ki2installcatalog.media_catalog(index)
    selected = "server-core" if profile == "bootstrap-stage1" else profile
    entry = next((p for p in catalog['profiles'] if p['id'] == selected), None)
    if entry is None:
        raise BootIsoError(f"Unknown installer profile: {profile}")
    if not entry['available']:
        raise BootIsoError(f"Installer profile {selected} is incomplete: {entry['missing']}")
    catalog['default_profile'] = selected
    return catalog


def verify_installer_display_name(package: Path) -> None:
    """Reject an old GUI payload even when current source has been renamed."""
    with tarfile.open(package, "r:gz") as archive:
        try:
            handle = archive.extractfile("rootfs/usr/bin/kiki-installer-gtk")
        except KeyError as exc:
            raise BootIsoError(f"GUI package has no installer executable: {package}") from exc
        if handle is None:
            raise BootIsoError(f"GUI package has no installer executable: {package}")
        binary = handle.read()
    c_installer = any(marker in binary for marker in (b"KIKI_INSTALLER_UI_V2", b"KIKI_INSTALLER_UI_V13_C"))
    redesigned = c_installer and b"KIKI OS Installer" in binary and b"Scratch Pad" not in binary
    legacy = b"KIKI OS Scratch Pad" in binary and b"KIKI OS Installer" not in binary and b"Go/GTK4" not in binary
    if not (redesigned or legacy):
        # The signed v1.3.0 installer embeds both labels. Accept that exact
        # archive for offline rebuilds of the existing release baseline.
        if hashlib.sha256(package.read_bytes()).hexdigest() == "8e6fae4ab4b1ad0fb5c2732780d063b108c13aaf644a68990d5040e25096332b":
            return
        raise BootIsoError(f"GUI package contains the old installer name; rebuild its KI2 before building an ISO: {package}")


def extract_package_members(package: Path, target_root: Path, wanted: set[str], prefixes: tuple[str, ...] = ()) -> int:
    extracted = 0
    with tarfile.open(package, "r:gz") as tar:
        for member in tar.getmembers():
            if not member.name.startswith("rootfs/"):
                continue
            rel = member.name[len("rootfs/") :]
            if not rel:
                continue
            include = rel in wanted or any(rel.startswith(prefix) for prefix in prefixes)
            if not include:
                continue
            dest = target_root / rel
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                dest.chmod(member.mode & 0o7777)
                extracted += 1
            elif member.isfile():
                dest.parent.mkdir(parents=True, exist_ok=True)
                handle = tar.extractfile(member)
                if handle is None:
                    continue
                with dest.open("wb") as out:
                    shutil.copyfileobj(handle, out)
                dest.chmod(member.mode & 0o7777)
                extracted += 1
            elif member.issym():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
                dest.symlink_to(member.linkname)
                extracted += 1
            elif member.islnk():
                dest.parent.mkdir(parents=True, exist_ok=True)
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
                linkname = member.linkname
                if linkname.startswith("rootfs/"):
                    linkname = linkname[len("rootfs/") :]
                target = target_root / linkname
                try:
                    if target.exists():
                        os.link(target, dest)
                    else:
                        dest.symlink_to(linkname)
                except OSError:
                    if target.exists() and target.is_file():
                        shutil.copy2(target, dest)
                    else:
                        dest.symlink_to(linkname)
                extracted += 1
    return extracted


def chmod_dynamic_loaders(root: Path) -> None:
    for rel in (
        "lib64/ld-linux-x86-64.so.2",
        "lib/ld-linux-x86-64.so.2",
        "lib/ld-linux.so.2",
        "usr/lib64/ld-linux-x86-64.so.2",
    ):
        path = root / rel
        if path.exists() and not path.is_symlink():
            path.chmod(0o755)


def link_installer_runtime_lib64(root: Path) -> None:
    lib = root / "lib"
    lib64 = root / "lib64"
    lib64.mkdir(parents=True, exist_ok=True)
    for path in sorted(lib.glob("*.so*")):
        if not path.is_file() and not path.is_symlink():
            continue
        dest = lib64 / path.name
        if dest.exists() or dest.is_symlink():
            continue
        dest.symlink_to(Path("../lib") / path.name)
    # Source-built Python/OpenSSL install their ABI under /usr/lib.
    # The bootstrap loader must find it even without an ld.so.cache.
    for path in sorted((root / "usr/lib").glob("*.so*")):
        if not path.is_file() and not path.is_symlink():
            continue
        dest = lib64 / path.name
        if not dest.exists() and not dest.is_symlink():
            dest.symlink_to(Path("../usr/lib") / path.name)


def restore_installer_partition_runtime(root: Path, package: Path) -> None:
    """Keep partition tools and their ABI together across lib and lib64 layouts."""
    stems = ("libblkid", "libfdisk", "libsmartcols", "libuuid", "libmount")
    lib64 = root / "lib64"
    lib64.mkdir(parents=True, exist_ok=True)
    # Remove GTK aliases before extracting regular files, which otherwise follow
    # symlinks into the older bundled ABI.
    for stem in stems:
        for path in lib64.glob(stem + ".so*"):
            path.unlink()
    extract_package_members(package, root, {"sbin/sfdisk", "sbin/fdisk", "sbin/cfdisk", "sbin/blkid"},
                            prefixes=("lib/", "lib64/"))
    link_installer_runtime_lib64(root)


def add_installer_runtime(root: Path, packages_dir: Path, installer_gtk: Path | None = None,
                          installer_tui: Path | None = None) -> dict[str, Any]:
    runtime = {
        "schema": "ki2-installer-runtime-v1",
        "packages": {},
        "tools": [
            "/bin/busybox",
            "/bin/tar",
            "/usr/bin/kiki-installer-tui",
            "/sbin/mkfs.vfat",
            "/sbin/fdisk",
            "/sbin/sfdisk",
            "/sbin/cfdisk",
            "/sbin/blkid",
            "/sbin/mkswap",
            "/sbin/swapon",
            "/usr/sbin/mke2fs",
            "/usr/sbin/mkfs.ext4",
        ],
    }
    glibc = latest_package(packages_dir, "glibc")
    busybox = latest_package(packages_dir, "busybox")
    e2fsprogs = latest_package(packages_dir, "e2fsprogs")
    util_linux = latest_package(packages_dir, "util-linux")
    ncurses = latest_package(packages_dir, "ncurses")
    installer_tui = installer_tui or latest_package(packages_dir, "kiki-installer-tui")
    if installer_gtk is None:
        try:
            installer_gtk = latest_package(packages_dir, "kiki-installer-gtk")
        except BootIsoError:
            installer_gtk = None

    runtime["packages"] = {
        "glibc": glibc.name,
        "busybox": busybox.name,
        "e2fsprogs": e2fsprogs.name,
        "util-linux": util_linux.name,
        "ncurses": ncurses.name,
        "kiki-installer-tui": installer_tui.name,
    }
    if installer_gtk is not None:
        verify_installer_display_name(installer_gtk)
        runtime["packages"]["kiki-installer-gtk"] = installer_gtk.name
        runtime["tools"].extend(["/usr/bin/cage", "/usr/bin/kiki-installer-gtk"])

    extract_package_members(
        glibc,
        root,
        {
            "etc/ld.so.cache",
        },
        prefixes=("lib64/",),
    )
    chmod_dynamic_loaders(root)
    extract_package_members(busybox, root, {"bin/busybox"})
    extract_package_members(
        ncurses,
        root,
        set(),
        prefixes=(
            "lib/libncursesw.so",
            "lib/libtinfo.so",
            "usr/share/terminfo/",
        ),
    )
    extract_package_members(
        e2fsprogs,
        root,
        {
            "usr/etc/mke2fs.conf",
            "usr/sbin/mke2fs",
            "usr/sbin/mkfs.ext4",
        },
    )
    extract_package_members(installer_tui, root, {"usr/bin/kiki-installer-tui"})
    if installer_gtk is not None:
        extract_package_members(installer_gtk, root, set(), prefixes=("",))
        runtime["graphical"] = {
            "enabled": True,
            "frontend": "/usr/bin/kiki-installer-gtk",
            "compositor": "/usr/bin/cage",
            "locale": "C.UTF-8",
            "font": "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
        }
    else:
        runtime["graphical"] = {"enabled": False, "fallback": "tui"}
    restore_installer_partition_runtime(root, util_linux)

    for dirname in ("bin", "sbin", "usr/bin", "usr/sbin", "usr/etc", "install"):
        (root / dirname).mkdir(parents=True, exist_ok=True)
    applets = {
        root / "bin" / "sh": "busybox",
        root / "bin" / "tar": "busybox",
        root / "bin" / "gzip": "busybox",
        root / "bin" / "gunzip": "busybox",
        root / "bin" / "cat": "busybox",
        root / "bin" / "ls": "busybox",
        root / "bin" / "mkdir": "busybox",
        root / "bin" / "mount": "busybox",
        root / "bin" / "umount": "busybox",
        root / "bin" / "sync": "busybox",
        root / "sbin" / "mdev": "../bin/busybox",
        root / "sbin" / "mkfs.vfat": "../bin/busybox",
        root / "sbin" / "mkswap": "../bin/busybox",
        root / "sbin" / "swapon": "../bin/busybox",
    }
    for link, target in applets.items():
        if link.exists() or link.is_symlink():
            link.unlink()
        link.symlink_to(target)
    (root / "install" / "runtime-manifest.json").write_text(
        json.dumps(runtime, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return runtime


def extract_kernel_from_package(package: Path, target: Path) -> Path | None:
    with tarfile.open(package, "r:gz") as tar:
        try:
            manifest = read_package_manifest(package)
        except (KeyError, json.JSONDecodeError, BootIsoError):
            return None
        if manifest.get("name") != "linux":
            return None

        candidates = [
            member
            for member in tar.getmembers()
            if member.isfile()
            and member.name.startswith("rootfs/boot/")
            and Path(member.name).name.startswith(("vmlinuz", "bzImage"))
        ]
        if not candidates:
            return None

        member = sorted(candidates, key=lambda item: item.name)[0]
        handle = tar.extractfile(member)
        if handle is None:
            return None
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(handle, out)
        target.chmod(0o644)
        return target


def find_kernel(rootfs_dir: Path, packages_dir: Path, work_dir: Path, requested: Path | None = None,
                pinned_filename: str | None = None) -> Path:
    if requested:
        if not requested.exists():
            raise BootIsoError(f"kernel image not found: {requested}")
        return requested

    if pinned_filename:
        package = packages_dir / pinned_filename
        if not package.is_file():
            raise BootIsoError(f"pinned kernel package missing: {package}; refusing an older cached kernel")
        extracted = extract_kernel_from_package(package, work_dir / "vmlinuz-kiki")
        if not extracted:
            raise BootIsoError(f"pinned kernel package has no kernel image: {package}")
        return extracted

    # The assembled rootfs may lag behind the signed package repository during
    # an installer-only rebuild.  Prefer the newest linux package so an ISO
    # cannot silently boot an older kernel than the one it distributes.
    if packages_dir.exists():
        matches = sorted(packages_dir.glob("linux-*.ki2"), reverse=True)
        for package in matches:
            extracted = extract_kernel_from_package(package, work_dir / "vmlinuz-kiki")
            if extracted:
                return extracted

    direct = rootfs_dir / "boot" / "vmlinuz-kiki"
    if direct.exists():
        return direct

    boot_dir = rootfs_dir / "boot"
    if boot_dir.exists():
        for candidate in sorted(boot_dir.glob("vmlinuz*")) + sorted(boot_dir.glob("bzImage*")):
            if candidate.is_file():
                return candidate

    raise BootIsoError(
        f"kernel image not found in {rootfs_dir / 'boot'} or {packages_dir}; build the linux package first"
    )


def require_tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise BootIsoError(f"required tool not found: {name}")
    return found


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compile_static_init(
    output: Path,
    work_dir: Path,
    *,
    cc: str,
    installer: bool = False,
    installed: bool = False,
    lab_autoinstall: bool = False,
) -> None:
    compiler = shutil.which(cc) or (cc if Path(cc).exists() else None)
    if not compiler:
        raise BootIsoError(f"C compiler not found: {cc}")

    source = work_dir / "kiki-init.c"
    init_source = INIT_C
    cloud_public = Path(__file__).resolve().parents[1] / 'distro/installer/cloud-install.ed25519.pub'
    if installer and cloud_public.is_file() and 'cloud_install_active' not in init_source:
        import ki2cloudseed
        init_source = ki2cloudseed.inject_init(init_source)
    source.write_text(init_source.strip() + "\n", encoding="utf-8")
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        compiler,
        "-Os",
        "-static",
        "-nostdlib",
        "-ffreestanding",
        "-fno-builtin",
        "-fno-stack-protector",
        "-fno-pic",
        "-no-pie",
        "-march=x86-64",
        "-mno-sse",
        "-mno-sse2",
        "-s",
        "-Wall",
        "-Wextra",
        "-Wno-unused-function",
        "-Wl,--build-id=none",
    ]
    if installer:
        cmd.append("-DKIKI_ENABLE_INSTALLER=1")
    if lab_autoinstall:
        if not installer:
            raise BootIsoError("lab autoinstall requires installer mode")
        cmd.append("-DKIKI_LAB_INSTALL=1")
    if installed:
        cmd.append("-DKIKI_INSTALLED_STAGE1=1")
    cmd.extend(["-o", str(output), str(source)])
    try:
        subprocess.run(cmd, check=True)
    except subprocess.CalledProcessError as exc:
        raise BootIsoError("static /init build failed; install gcc in the builder") from exc
    output.chmod(0o755)


class _NewcStream:
    def __init__(self, output: Any):
        self.output = output
        self.size = 0

    def __len__(self) -> int:
        return self.size

    def extend(self, data: bytes) -> None:
        self.output.write(data)
        self.size += len(data)


def _pad4(buffer: bytearray | _NewcStream) -> None:
    buffer.extend(b"\0" * ((4 - (len(buffer) % 4)) % 4))


def _add_newc_entry(buffer: bytearray | _NewcStream, ino: int, name: str, data: bytes | Path, mode: int, mtime: int, nlink: int) -> None:
    name_bytes = name.encode("utf-8") + b"\0"
    size = data.stat().st_size if isinstance(data, Path) else len(data)
    fields = [
        "070701",
        f"{ino:08x}",
        f"{mode:08x}",
        f"{0:08x}",
        f"{0:08x}",
        f"{nlink:08x}",
        f"{mtime:08x}",
        f"{size:08x}",
        f"{0:08x}",
        f"{0:08x}",
        f"{0:08x}",
        f"{0:08x}",
        f"{len(name_bytes):08x}",
        f"{0:08x}",
    ]
    buffer.extend("".join(fields).encode("ascii"))
    buffer.extend(name_bytes)
    _pad4(buffer)
    if isinstance(data, Path):
        copied = 0
        with data.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                buffer.extend(block)
                copied += len(block)
        if copied != size:
            raise BootIsoError(f"initramfs input changed while archiving: {data}")
    else:
        buffer.extend(data)
    _pad4(buffer)


def write_newc_gzip(source_dir: Path, output: Path) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(filename=str(output), mode="wb", compresslevel=9, mtime=0) as gz:
        archive = _NewcStream(gz)
        ino = 1
        for path in sorted(source_dir.rglob("*")):
            rel = path.relative_to(source_dir).as_posix()
            st = os.lstat(path)
            perm = stat.S_IMODE(st.st_mode)
            mtime = int(st.st_mtime)
            if path.is_symlink():
                _add_newc_entry(archive, ino, rel, os.readlink(path).encode("utf-8"), stat.S_IFLNK | 0o777, mtime, 1)
            elif path.is_dir():
                _add_newc_entry(archive, ino, rel, b"", stat.S_IFDIR | perm, mtime, 2)
            elif path.is_file():
                _add_newc_entry(archive, ino, rel, path, stat.S_IFREG | perm, mtime, 1)
            ino += 1
        _add_newc_entry(archive, ino, "TRAILER!!!", b"", 0, 0, 1)


def add_media_verifier(root: Path, packages_dir: Path, public_key: Path) -> None:
    import ki2repo
    # Parse as a PUBLIC key; private signing keys must never enter the image.
    public_der = ki2repo.run_openssl(["pkey", "-pubin", "-in", str(public_key), "-outform", "DER"])
    if len(public_der) != 44 or public_der[:12] != bytes.fromhex("302a300506032b6570032100"):
        raise BootIsoError("installer trust key must be Ed25519")
    for name in ("python", "openssl", "expat", "libffi", "xz", "zlib"):
        extract_package_members(latest_package(packages_dir, name), root, set(), prefixes=("",))
    # GTK's bundled host ABI can shadow newer libfdisk dependencies.
    # Restore a matching util-linux ABI after the graphical stack is extracted.
    restore_installer_partition_runtime(root, latest_package(packages_dir, "util-linux"))
    scripts = root / "usr/lib/kiki-installer"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in ("ki2media.py", "ki2repo.py", "ki2build.py", "ki2disk.py", "ki2network.py", "ki2provenance.py"):
        shutil.copy2(Path(__file__).resolve().parent / name, scripts / name)
    trust = root / "etc/ki2/trust/installer-repo.ed25519.pub"
    trust.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(public_key, trust)
    trust.chmod(0o644)
    cloud_public = Path(__file__).resolve().parents[1] / 'distro/installer/cloud-install.ed25519.pub'
    if cloud_public.is_file():
        shutil.copy2(Path(__file__).with_name('ki2cloudseed.py'), scripts / 'ki2cloudseed.py')
        shutil.copy2(cloud_public, trust.parent / 'cloud-install.ed25519.pub')
    link_installer_runtime_lib64(root)


def add_netinstall_runtime(root: Path, packages_dir: Path, public_key: Path, kernel_digest: str) -> None:
    import ki2installcatalog
    import ki2netinstall
    import ki2repo
    public_der = ki2repo.run_openssl(['pkey', '-pubin', '-in', str(public_key), '-outform', 'DER'])
    if hashlib.sha256(public_der).hexdigest() != ki2netinstall.OFFICIAL_KEY_SHA256:
        raise BootIsoError('Netinstall requires the pinned official KI2 Ed25519 public key')
    extract_package_members(latest_package(packages_dir, 'ca-certificates'), root,
                            {'etc/ssl/certs/ca-certificates.crt'})
    if not (root / 'etc/ssl/certs/ca-certificates.crt').is_file():
        raise BootIsoError('Netinstall CA bundle missing from runtime')
    scripts = root / 'usr/lib/kiki-installer'
    for name in ('ki2netinstall.py', 'ki2netinstall-dhcp.sh', 'ki2installcatalog.py'):
        shutil.copyfile(Path(__file__).with_name(name), scripts / name)
    (scripts / 'ki2netinstall-dhcp.sh').chmod(0o755)
    (root / 'etc/kiki').mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ki2installcatalog.catalog_path(), root / 'etc/kiki/netinstall-groups.json')
    shutil.copyfile(public_key, root / 'etc/ki2/trust/netinstall-repo.ed25519.pub')
    (root / 'etc/kiki/netinstall.json').write_text(json.dumps({'kernel_sha256': kernel_digest}) + '\n')


def build_initramfs(
    output: Path,
    work_dir: Path,
    *,
    arch: str,
    profile: str,
    cc: str,
    installer: bool = False,
    installed: bool = False,
    install_image: Path | None = None,
    packages_dir: Path | None = None,
    installer_gtk: Path | None = None,
    installer_tui: Path | None = None,
    media_public_key: Path | None = None,
    installer_catalog: dict | None = None,
    installer_origin: dict | None = None,
    lab_autoinstall: bool = False,
    netinstall_key: Path | None = None,
    netinstall_kernel_digest: str = '',
) -> None:
    root = work_dir / "initramfs-root"
    if root.exists():
        shutil.rmtree(root)
    for dirname in ("dev", "etc", "proc", "run", "sys", "tmp"):
        (root / dirname).mkdir(parents=True, exist_ok=True)
    (root / "tmp").chmod(0o1777)

    compile_static_init(root / "init", work_dir, cc=cc, installer=installer, installed=installed,
                        lab_autoinstall=lab_autoinstall)
    installer_runtime: dict[str, Any] | None = None
    if installer:
        if packages_dir is None or not packages_dir.exists():
            raise BootIsoError("installer mode needs built glibc, busybox, and e2fsprogs packages for the runtime")
        installer_runtime = add_installer_runtime(root, packages_dir, installer_gtk, installer_tui)
        if installer_catalog is not None:
            catalog_path = root / 'etc/kiki/installer-media.ini'
            catalog_path.parent.mkdir(parents=True, exist_ok=True)
            catalog_path.write_text(ki2installcatalog.media_ini(installer_catalog), encoding='utf-8')
        if media_public_key is None or not media_public_key.is_file():
            raise BootIsoError("installer requires --media-public-key pointing to a trusted Ed25519 public key")
        add_media_verifier(root, packages_dir, media_public_key)
        if netinstall_key is not None:
            add_netinstall_runtime(root, packages_dir, netinstall_key, netinstall_kernel_digest)
        if installer_origin is not None:
            (root / "etc/kiki/installer-origin.json").write_text(json.dumps(installer_origin, sort_keys=True) + "\n", encoding="utf-8")
    if install_image:
        install_dir = root / "install"
        install_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(install_image, install_dir / "kiki-stage1.img")
        (install_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "schema": "ki2-install-image-v1",
                    "path": "/install/kiki-stage1.img",
                    "size": install_image.stat().st_size,
                    "sha256": sha256_file(install_image),
                    "mode": "installed-stage1",
                    "installer_runtime": installer_runtime,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    (root / "etc" / "os-release").write_text(
        "\n".join(
            [
                f'NAME="KIKI OS {"Installer" if installer else "Installed Systemd Handoff" if installed else "Boot Smoke"}"',
                "ID=kiki",
                f'VERSION="{profile}"',
                f'KIKI_ARCH="{arch}"',
                f'KIKI_INSTALLER="{"1" if installer else "0"}"',
                f'KIKI_SYSTEMD_HANDOFF="{"1" if installed else "0"}"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    (root / "README").write_text(
        "This initramfs is generated by tools/ki2bootiso.py for KIKI VM boot media.\n",
        encoding="utf-8",
    )
    write_newc_gzip(root, output)


def grub_cfg(profile: str, arch: str, *, installer: bool = False, installed: bool = False) -> str:
    title = "installer" if installer else "installed systemd handoff" if installed else "boot smoke"
    boot_flag = "installer" if installer else "installed" if installed else "smoke"
    ui_default = " kiki.ui=gui" if installer else ""
    auto_args = f"keep_bootcon loglevel=4 panic=-1 init=/init kiki.boot={boot_flag}{ui_default}"
    tui_args = f"keep_bootcon loglevel=4 panic=-1 init=/init kiki.boot={boot_flag} kiki.ui=tui"
    cli_args = f"keep_bootcon loglevel=4 panic=-1 init=/init kiki.boot={boot_flag} kiki.ui=cli"
    uefi_args = f"{auto_args} video=efifb:1024x768"
    hyperv_args = f"{auto_args} video=hyperv_fb:1024x768 video=efifb:1024x768 fbcon=map:0"
    bios_args = f"quiet loglevel=3 nomodeset vga=normal panic=-1 init=/init kiki.boot={boot_flag} kiki.ui=cli"
    debug_args = (
        f"keep_bootcon ignore_loglevel loglevel=7 panic=-1 init=/init kiki.boot={boot_flag} "
        "video=hyperv_fb:1024x768 video=efifb:1024x768 fbcon=map:0 efi=debug kiki.ui=cli"
    )
    return "\n".join(
        [
            "insmod all_video",
            "insmod efi_gop",
            "insmod efi_uga",
            "insmod font",
            "insmod gfxterm",
            "serial --unit=0 --speed=115200 --word=8 --parity=no --stop=1",
            "if loadfont /boot/grub/fonts/unicode.pf2; then",
            "    terminal_output gfxterm",
            "else",
            "    terminal_output console serial",
            "fi",
            "terminal_input console serial",
            "set gfxmode=1024x768,800x600,auto",
            "set gfxpayload=keep",
            "set timeout=4",
            "set default=0",
            "if [ -f /boot/grub/kiki/theme.txt ]; then",
            "    if insmod gfxmenu; then",
            "        if insmod png; then",
            "            set theme=/boot/grub/kiki/theme.txt",
            "            export theme",
            "        fi",
            "    fi",
            "fi",
            "",
            f'menuentry "KIKI OS {"graphical installer (default)" if installer else title + " (" + arch + ", auto console)"}" {{',
            "    set gfxpayload=keep",
            f"    linux /boot/vmlinuz-kiki console=tty0 {auto_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
            *(
                [
                    f'menuentry "KIKI OS full-screen TUI installer ({arch})" {{',
                    "    set gfxpayload=keep",
                    f"    linux /boot/vmlinuz-kiki console=tty0 {tui_args}",
                    "    initrd /boot/initramfs-kiki.img",
                    "}",
                    "",
                    f'menuentry "KIKI OS graphical installer with local root diagnostic console ({arch})" {{',
                    "    set gfxpayload=keep",
                    f"    linux /boot/vmlinuz-kiki console=tty0 {auto_args} kiki.diag=1",
                    "    initrd /boot/initramfs-kiki.img",
                    "}",
                    "",
                    f'menuentry "KIKI OS CLI installer ({arch}, safe fallback)" {{',
                    "    set gfxpayload=text",
                    f"    linux /boot/vmlinuz-kiki console=tty0 {cli_args}",
                    "    initrd /boot/initramfs-kiki.img",
                    "}",
                    "",
                ]
                if installer
                else []
            ),
            f'menuentry "KIKI OS {title} ({arch}, UEFI framebuffer)" {{',
            "    set gfxpayload=keep",
            f"    linux /boot/vmlinuz-kiki console=tty0 {uefi_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
            f'menuentry "KIKI OS {title} ({arch}, Hyper-V framebuffer)" {{',
            "    set gfxpayload=keep",
            f"    linux /boot/vmlinuz-kiki console=tty0 {hyperv_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
            f'menuentry "KIKI OS {title} ({arch}, BIOS VGA text)" {{',
            "    set gfxpayload=text",
            f"    linux /boot/vmlinuz-kiki console=tty0 {bios_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
            f'menuentry "KIKI OS {title} ({arch}, serial + VGA)" {{',
            "    set gfxpayload=keep",
            f"    linux /boot/vmlinuz-kiki console=tty0 console=ttyS0,115200n8 {cli_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
            f'menuentry "KIKI OS {title} ({arch}, serial console)" {{',
            f"    linux /boot/vmlinuz-kiki console=ttyS0,115200n8 {bios_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
            f'menuentry "KIKI OS {title} ({arch}, debug Hyper-V EFI)" {{',
            "    set gfxpayload=keep",
            f"    linux /boot/vmlinuz-kiki console=tty0 console=ttyS0,115200n8 earlyprintk=efi,keep earlycon=uart8250,io,0x3f8,115200n8 {debug_args}",
            "    initrd /boot/initramfs-kiki.img",
            "}",
            "",
        ]
    )


def install_boot_branding(brand_dir: Path, tree_dir: Path) -> dict[str, str]:
    image = brand_dir / "kikios-kiki-wordmark-boot-v2.png"
    background = brand_dir / "grub-background-v2.png"
    theme = brand_dir / "grub-theme.txt"
    for source in (image, background, theme):
        if not source.is_file() or source.is_symlink():
            raise BootIsoError(f"required boot branding file missing or not regular: {source}")
    png_header = image.read_bytes()[:24]
    if png_header[:8] != b"\x89PNG\r\n\x1a\n" or png_header[12:16] != b"IHDR":
        raise BootIsoError(f"boot logo is not a PNG: {image}")
    image_width = int.from_bytes(png_header[16:20], "big")
    image_height = int.from_bytes(png_header[20:24], "big")
    theme_text = theme.read_text(encoding="utf-8")
    image_block = theme_text.split("+ image {", 1)[-1].split("}", 1)[0]
    import re
    width_match = re.search(r"(?m)^\s*width\s*=\s*(\d+)\s*$", image_block)
    height_match = re.search(r"(?m)^\s*height\s*=\s*(\d+)\s*$", image_block)
    if (not width_match or not height_match or image_width == 0 or image_height == 0
            or image_width * int(height_match.group(1)) != image_height * int(width_match.group(1))):
        raise BootIsoError("boot logo theme dimensions must preserve the PNG aspect ratio")
    target = tree_dir / "boot/grub/kiki"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(image, target / "logo.png")
    shutil.copy2(background, target / "background.png")
    shutil.copy2(theme, target / "theme.txt")
    return {"theme": "boot/grub/kiki/theme.txt", "logo": "boot/grub/kiki/logo.png",
            "background": "boot/grub/kiki/background.png", "logo_sha256": sha256_file(image),
            "background_sha256": sha256_file(background), "theme_sha256": sha256_file(theme)}


def prepare_boot_iso_tree(
    rootfs_dir: Path,
    repo_dir: Path,
    tree_dir: Path,
    *,
    kernel: Path,
    initramfs: Path,
    arch: str,
    profile: str,
    label: str,
    include_payload: bool = True,
    installer: bool = False,
    installed: bool = False,
    install_image: Path | None = None,
    packages_dir: Path | None = None,
    installed_initramfs: Path | None = None,
    efi_bootloader: Path | None = None,
    build_info: dict[str, Any] | None = None,
    release_name: str | None = None,
    brand_dir: Path | None = None,
) -> dict[str, Any]:
    if not rootfs_dir.exists():
        raise BootIsoError(f"rootfs directory not found: {rootfs_dir}")
    if include_payload and not repo_dir.exists():
        raise BootIsoError(f"repository directory not found: {repo_dir}")
    if not kernel.exists():
        raise BootIsoError(f"kernel image not found: {kernel}")
    if not initramfs.exists():
        raise BootIsoError(f"initramfs not found: {initramfs}")

    if tree_dir.exists():
        shutil.rmtree(tree_dir)
    (tree_dir / "boot" / "grub").mkdir(parents=True)
    (tree_dir / "kiki").mkdir(parents=True)
    branding = install_boot_branding(brand_dir, tree_dir) if brand_dir is not None else None

    shutil.copy2(kernel, tree_dir / "boot" / "vmlinuz-kiki")
    shutil.copy2(initramfs, tree_dir / "boot" / "initramfs-kiki.img")
    installed_initramfs_meta: dict[str, Any] | None = None
    if installer and installed_initramfs:
        if not installed_initramfs.exists():
            raise BootIsoError(f"installed initramfs not found: {installed_initramfs}")
        shutil.copy2(installed_initramfs, tree_dir / "boot" / "initramfs-kiki-installed.img")
        installed_initramfs_meta = {
            "path": "boot/initramfs-kiki-installed.img",
            "size": installed_initramfs.stat().st_size,
            "sha256": sha256_file(installed_initramfs),
        }
    (tree_dir / "boot" / "grub" / "grub.cfg").write_text(
        grub_cfg(profile, arch, installer=installer, installed=installed),
        encoding="utf-8",
    )

    efi_bootloader_meta: dict[str, Any] | None = None
    if installer and efi_bootloader:
        if not efi_bootloader.exists():
            raise BootIsoError(f"UEFI bootloader not found: {efi_bootloader}")
        efi_target = tree_dir / "kiki" / "bootloader" / "EFI" / "BOOT" / "BOOTX64.EFI"
        efi_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(efi_bootloader, efi_target)
        efi_bootloader_meta = {
            "path": "kiki/bootloader/EFI/BOOT/BOOTX64.EFI",
            "size": efi_bootloader.stat().st_size,
            "sha256": sha256_file(efi_bootloader),
        }

    payload: dict[str, str] = {}
    package_media: dict[str, Any] = {
        "path": None,
        "copied": 0,
        "missing": [],
        "total_size": 0,
    }
    if include_payload:
        copytree_contents(repo_dir, tree_dir / "kiki" / "repo")
        if installer:
            index = json.loads((repo_dir / f"index.{arch}.json").read_text(encoding='utf-8'))
            catalog = ki2installcatalog.media_catalog(index)
            (tree_dir / 'kiki/installer-catalog.json').write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        package_media = copy_package_payloads(repo_dir, packages_dir, tree_dir / "kiki" / "packages" / arch, arch)
        write_rootfs_tar(rootfs_dir, tree_dir / "kiki" / "rootfs.tar.gz")
        payload = {"rootfs": "kiki/rootfs.tar.gz", "repo": "kiki/repo"}
        if package_media.get("copied", 0):
            payload["packages"] = f"kiki/packages/{arch}"

    install_image_meta: dict[str, Any] | None = None
    if installer and install_image:
        if not install_image.exists():
            raise BootIsoError(f"install image not found: {install_image}")
        install_dir = tree_dir / "install"
        install_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(install_image, install_dir / "kiki-stage1.img")
        install_image_meta = {
            "path": "install/kiki-stage1.img",
            "size": install_image.stat().st_size,
            "sha256": sha256_file(install_image),
        }

    boot_mode = "installer-stage1" if installer else "installed-systemd-handoff" if installed else "vm-smoke"
    manifest = {
        "schema": "ki2-bootiso-v1",
        "arch": arch,
        "profile": profile,
        "release": release_name or profile,
        "label": label,
        "created_at": dt.datetime.now(UTC).isoformat(),
        "build": build_info or {},
        "bootable": True,
        "bootloader": "grub-mkrescue",
        "branding": branding,
        "firmware": {
            "bios": True,
            "uefi": True,
            "secure_boot": False,
            "secure_boot_note": "Disable Secure Boot for Hyper-V Generation 2 and other UEFI VMs; this development media is not signed.",
        },
        "kernel": "boot/vmlinuz-kiki",
        "initramfs": "boot/initramfs-kiki.img",
        "boot_mode": boot_mode,
        "installer": {
            "enabled": installer,
            "interface": "gui-tui-cli" if installer else None,
            "interface_order": ["gtk4", "fullscreen-tui", "cli"] if installer else [],
            "strategy": "guided-disk-partition-format-extract-selected-packages-uefi-boot" if installer else None,
            "confirmation": "erase-consent-checkbox-or-y/N" if installer else None,
            "install_image": install_image_meta,
            "package_selection": installer,
            "installed_initramfs": installed_initramfs_meta,
            "uefi_fallback_bootloader": efi_bootloader_meta,
        },
        "payload": payload,
        "package_media": package_media,
        "notes": [
            (
                "This image tries GTK 4 first, then the full-screen TUI, and finally the stage-1 CLI fallback."
                if installer
                else "This image is an installed systemd handoff boot target."
                if installed
                else "This image is bootable in a VM and stops at a generated smoke-test /init."
            ),
            "The guided installer currently installs UEFI fallback boot files; BIOS disk GRUB installation is a later milestone.",
        ],
    }
    (tree_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (tree_dir / "README.txt").write_text(
        "\n".join(
            [
                "KIKI OS installer media" if installer else "KIKI OS installed systemd handoff media" if installed else "KIKI OS boot smoke media",
                "",
                f"Profile: {profile}",
                f"Architecture: {arch}",
                "",
                "Boot path:",
                "- Firmware: BIOS/MBR or UEFI without Secure Boot",
                "- GRUB loads /boot/vmlinuz-kiki",
                "- GRUB loads /boot/initramfs-kiki.img",
                "- Linux runs the generated /init program",
                "",
                (
                    "The GTK installer is the default boot choice and automatically falls back to the TUI; the shared installer can select packages, partition a disk, format ESP/root filesystems, extract selected packages, and install UEFI fallback boot files."
                    if installer
                    else "This is the installed systemd handoff boot target."
                    if installed
                    else "This proves boot media generation. Disk installation is a later milestone."
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )
    return manifest


def find_grub_mkrescue() -> str:
    for name in ("grub-mkrescue", "grub2-mkrescue"):
        found = shutil.which(name)
        if found:
            return found
    raise BootIsoError("GRUB rescue ISO builder not found; install grub2-tools-extra and xorriso")


def find_grub_mkstandalone() -> str | None:
    for name in ("grub-mkstandalone", "grub2-mkstandalone"):
        found = shutil.which(name)
        if found:
            return found
    return None


def find_grub_unicode_font() -> Path | None:
    candidates = [
        Path("/usr/share/grub/unicode.pf2"),
        Path("/usr/share/grub2/unicode.pf2"),
        Path("/boot/grub/fonts/unicode.pf2"),
        Path("/boot/grub2/fonts/unicode.pf2"),
    ]
    for path in candidates:
        if path.exists():
            return path
    return None


def find_qemu_img() -> str | None:
    return shutil.which("qemu-img")


def tool_supports_option(tool: str, option: str) -> bool:
    try:
        result = subprocess.run(
            [tool, "--help"],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
    except OSError:
        return False
    return option in result.stdout


def build_boot_iso(tree_dir: Path, output: Path) -> None:
    tool = find_grub_mkrescue()
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_output = output.with_suffix(output.suffix + ".tmp")
    if tmp_output.exists():
        tmp_output.unlink()
    cmd = [tool]
    if tool_supports_option(tool, "--disable-shim-lock"):
        cmd.append("--disable-shim-lock")
    cmd.extend(["-o", str(tmp_output), str(tree_dir)])
    subprocess.run(cmd, check=True)
    tmp_output.replace(output)


def build_uefi_fallback_bootloader(output: Path, work_dir: Path) -> bool:
    tool = find_grub_mkstandalone()
    if not tool:
        return False
    cfg = work_dir / "uefi-fallback-grub.cfg"
    cfg.write_text(
        "\n".join(
            [
                "insmod part_gpt",
                "insmod part_msdos",
                "insmod fat",
                "insmod ext2",
                "insmod search_fs_file",
                "insmod configfile",
                "insmod all_video",
                "insmod font",
                "insmod gfxterm",
                "serial --unit=0 --speed=115200 --word=8 --parity=no --stop=1",
                "if loadfont /boot/grub/fonts/unicode.pf2; then",
                "    terminal_output gfxterm",
                "else",
                "    terminal_output console serial",
                "fi",
                "terminal_input console serial",
                "set gfxmode=1024x768,800x600,auto",
                "set gfxpayload=keep",
                "set timeout=3",
                "search --file --set=root /boot/grub/kiki-installed.cfg",
                "if [ -e /boot/grub/kiki-installed.cfg ]; then",
                "    configfile /boot/grub/kiki-installed.cfg",
                "fi",
                "echo 'KIKI installed boot config was not found.'",
                "echo 'Check that the EFI system partition contains /boot/grub/kiki-installed.cfg.'",
                "sleep --interruptible 10",
                "",
            ]
        ),
        encoding="utf-8",
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        tool,
        "-O",
        "x86_64-efi",
        "--modules=part_gpt part_msdos fat ext2 normal configfile search search_fs_file linux all_video efi_gop efi_uga gfxterm gfxmenu png font serial terminal",
        "-o",
        str(output),
        f"boot/grub/grub.cfg={cfg}",
    ]
    font = find_grub_unicode_font()
    if font:
        cmd.append(f"boot/grub/fonts/unicode.pf2={font}")
    subprocess.run(cmd, check=True)
    return True


def build_hyperv_vhdx(source_image: Path, output: Path, *, required: bool = False) -> bool:
    tool = find_qemu_img()
    if not tool:
        if required:
            raise BootIsoError("qemu-img not found; install qemu-img to create Hyper-V VHDX media")
        return False
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp_output = output.with_suffix(output.suffix + ".tmp")
    if tmp_output.exists():
        tmp_output.unlink()
    try:
        subprocess.run(
            [
                tool,
                "convert",
                "-f",
                "raw",
                "-O",
                "vhdx",
                "-o",
                "subformat=dynamic",
                str(source_image),
                str(tmp_output),
            ],
            check=True,
        )
        tmp_output.replace(output)
    except OSError as exc:
        if required:
            raise BootIsoError(f"Hyper-V VHDX media could not be written: {exc}") from exc
        if tmp_output.exists():
            tmp_output.unlink()
        return False
    return True


def default_hyperv_vhdx_output(repo_root: Path, profile: str, arch: str) -> Path:
    return repo_root / "dist" / "iso" / f"kiki-{profile_release_name(profile)}-installed-hyperv-{arch}.vhdx"


def command_build(args: argparse.Namespace) -> None:
    if args.lab_autoinstall and (args.mode != "installer" or args.initramfs is not None):
        raise BootIsoError("--lab-autoinstall requires installer mode and a locally built initramfs")
    repo_root = args.repo_root.resolve()
    rootfs_dir = (args.rootfs_dir or repo_root / "dist" / "rootfs" / args.profile).resolve()
    repo_dir = (args.repo_dir or repo_root / "dist" / "ki2" / "repo").resolve()
    packages_dir = (args.packages_dir or repo_root / "dist" / "ki2" / "packages" / args.arch).resolve()
    suffix = "installer" if args.mode == "installer" else "installed" if args.mode == "installed" else "boot"
    build_info = iso_build_info(repo_root, args.build_inputs)
    release_name = iso_release_name(repo_dir, args.arch, args.profile, args.release_name)
    output = (args.output or default_iso_output(repo_root, release_name, suffix, args.arch, build_info)).resolve()
    label = args.label or f"KIKI_{args.profile}_{suffix}_{args.arch}".replace("-", "_").upper()
    installer = args.mode == "installer"
    def pinned_frontend(name: str, package: Path | None, digest: str | None) -> Path | None:
        if package is None and digest is None:
            return None
        if not installer or args.initramfs is not None or package is None or digest is None:
            raise BootIsoError(f"--installer-{name}-package and --installer-{name}-sha256 require a locally built installer initramfs")
        package = package.resolve()
        if not package.is_file() or sha256_file(package) != digest:
            raise BootIsoError(f"installer-only {name.upper()} package SHA-256 mismatch")
        import ki2build
        if ki2build.read_package_manifest(package).get("name") != f"kiki-installer-{name}":
            raise BootIsoError(f"installer-only package must be kiki-installer-{name}")
        return package
    installer_gtk = pinned_frontend("gtk", args.installer_gtk_package, args.installer_gtk_sha256)
    installer_tui = pinned_frontend("tui", args.installer_tui_package, args.installer_tui_sha256)
    installer_catalog = None
    installer_origin = None
    netinstall_key = args.netinstall_public_key
    netinstall_kernel_digest = ''
    boot_kernel_filename = ''
    if netinstall_key is not None:
        import ki2media
        if not installer or args.no_payload or args.initramfs is not None or args.kernel is not None:
            raise BootIsoError('Netinstall requires installer media with locally assembled runtime and signed boot kernel')
        index = ki2media.read_json_bytes((repo_dir / 'index.x86_64.json').read_bytes())
        kernels = [entry for entry in index['packages'] if entry['name'] == 'linux']
        if len(kernels) != 1 or not re.fullmatch(r'linux-[A-Za-z0-9._+-]+\.ki2', kernels[0]['file']):
            raise BootIsoError('Netinstall requires one signed boot kernel package')
        boot_kernel_filename = kernels[0]['file']
        netinstall_kernel_digest = sha256_file(packages_dir / boot_kernel_filename)
        if netinstall_kernel_digest != kernels[0]['sha256']:
            raise BootIsoError('Netinstall boot kernel SHA-256 mismatch')
    if installer and not args.no_payload:
        import ki2provenance
        installer_origin = ki2provenance.media_origin(build_info, repo_dir, args.arch)
        installer_catalog = verify_installer_default_packages(repo_dir, args.arch, args.profile)
    installed = args.mode == "installed"
    hyperv_vhdx = args.hyperv_vhdx.resolve() if args.hyperv_vhdx else default_hyperv_vhdx_output(repo_root, args.profile, args.arch).resolve()
    wrote_hyperv_vhdx = False
    installed_initramfs: Path | None = None
    efi_bootloader: Path | None = None

    with tempfile.TemporaryDirectory(prefix="ki2bootiso-") as tmp:
        work_dir = Path(tmp)
        import ki2build
        kernel_recipe = ki2build.load_recipes(repo_root / "distro/recipes")["linux"]
        kernel = find_kernel(rootfs_dir, packages_dir, work_dir / "kernel", requested=args.kernel,
                             pinned_filename=boot_kernel_filename or ki2build.package_filename(kernel_recipe, args.arch))
        install_image = args.install_image.resolve() if args.install_image else None
        if installer:
            installed_initramfs = work_dir / "installed-initramfs-kiki.img"
            build_initramfs(
                installed_initramfs,
                work_dir / "installed-initramfs",
                arch=args.arch,
                profile=args.profile,
                cc=args.cc,
                installed=True,
            )
            efi_bootloader = work_dir / "BOOTX64.EFI"
            if not build_uefi_fallback_bootloader(efi_bootloader, work_dir):
                efi_bootloader = None
                print("ki2bootiso: grub-mkstandalone not found; guided UEFI bootloader payload skipped", file=sys.stderr)
        if installer and install_image is None and not args.no_install_image:
            installed_tree = work_dir / "installed-iso-tree"
            install_image = work_dir / f"kiki-{args.profile}-installed-{args.arch}.img"
            prepare_boot_iso_tree(
                rootfs_dir,
                repo_dir,
                installed_tree,
                kernel=kernel,
                initramfs=installed_initramfs,
                arch=args.arch,
                profile=args.profile,
                label=f"KIKI_{args.profile}_INSTALLED_{args.arch}".replace("-", "_").upper(),
                include_payload=not args.no_payload,
                installed=True,
                packages_dir=packages_dir,
                build_info=build_info,
                release_name=release_name,
            )
            if not args.dry_run:
                build_boot_iso(installed_tree, install_image)
                if not args.no_hyperv_vhdx:
                    wrote_hyperv_vhdx = build_hyperv_vhdx(
                        install_image,
                        hyperv_vhdx,
                        required=args.hyperv_vhdx is not None,
                    )
                    if not wrote_hyperv_vhdx:
                        print("ki2bootiso: qemu-img not found; skipped Hyper-V VHDX media", file=sys.stderr)

        external_install_image = (
            install_image
            if installer and not args.no_install_image and install_image is not None and install_image.exists()
            else None
        )
        if installer and external_install_image and not wrote_hyperv_vhdx and not args.no_hyperv_vhdx and not args.dry_run:
            wrote_hyperv_vhdx = build_hyperv_vhdx(
                external_install_image,
                hyperv_vhdx,
                required=args.hyperv_vhdx is not None,
            )
            if not wrote_hyperv_vhdx:
                print("ki2bootiso: qemu-img not found; skipped Hyper-V VHDX media", file=sys.stderr)
        embed_install_image = external_install_image if args.embed_install_image else None
        initramfs = args.initramfs or work_dir / "initramfs-kiki.img"
        if args.initramfs is None:
            build_initramfs(
                initramfs,
                work_dir / "outer-initramfs",
                arch=args.arch,
                profile=args.profile,
                cc=args.cc,
                installer=installer,
                installed=installed,
                install_image=embed_install_image,
                packages_dir=packages_dir if installer else None,
                installer_gtk=installer_gtk,
                installer_tui=installer_tui,
                media_public_key=args.media_public_key,
                installer_catalog=installer_catalog,
                installer_origin=installer_origin,
                lab_autoinstall=args.lab_autoinstall,
                netinstall_key=netinstall_key,
                netinstall_kernel_digest=netinstall_kernel_digest,
            )

        tree_dir = args.keep_tree or work_dir / "iso-tree"
        manifest = prepare_boot_iso_tree(
            rootfs_dir,
            repo_dir,
            tree_dir,
            kernel=kernel,
            initramfs=initramfs,
            arch=args.arch,
            profile=args.profile,
            label=label,
            include_payload=not args.no_payload,
            installer=installer,
            installed=installed,
            install_image=external_install_image,
            packages_dir=packages_dir,
            installed_initramfs=installed_initramfs,
            efi_bootloader=efi_bootloader,
            build_info=build_info,
            release_name=release_name,
            brand_dir=repo_root / "assets/brand" if installer else None,
        )
        if args.build_inputs is not None:
            shutil.copyfile(args.build_inputs, tree_dir / "kiki/build-inputs.json")
        if args.dry_run:
            print(f"would build bootable ISO: {output}")
            if installer and not args.no_install_image and not args.no_hyperv_vhdx:
                print(f"would build Hyper-V VHDX: {hyperv_vhdx}")
            print(json.dumps(manifest, indent=2, sort_keys=True))
            return
        build_boot_iso(tree_dir, output)

    print(f"ki2bootiso: wrote {output}")
    if wrote_hyperv_vhdx:
        print(f"ki2bootiso: wrote {hyperv_vhdx}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Create a bootable KIKI VM smoke ISO")
    parser.add_argument("--repo-root", type=Path, default=default_repo_root())
    parser.add_argument("--arch", default="x86_64")
    parser.add_argument("--profile", default="bootstrap-stage1")
    parser.add_argument("--release-name", default=None, help="release/channel name for default ISO filenames; defaults to repository metadata channel")
    parser.add_argument("--build-inputs", type=Path, default=None, help="verified source archive and input SHA receipt")
    parser.add_argument("--rootfs-dir", type=Path, default=None)
    parser.add_argument("--repo-dir", type=Path, default=None)
    parser.add_argument("--packages-dir", type=Path, default=None)
    parser.add_argument("--kernel", type=Path, default=None)
    parser.add_argument("--initramfs", type=Path, default=None)
    parser.add_argument("--installer-gtk-package", type=Path, help="verified KI2 used only in the installer initramfs")
    parser.add_argument("--installer-tui-package", type=Path, help="verified TUI KI2 used only in the installer initramfs")
    parser.add_argument("--installer-tui-sha256", help="expected SHA-256 of the installer-only TUI package")
    parser.add_argument("--installer-gtk-sha256", help="SHA-256 pinned by the source repository for the installer-only package")
    parser.add_argument("--netinstall-public-key", type=Path, help="enable official online KI2 installation with the pinned public key")
    parser.add_argument("--install-image", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--label", default=None)
    parser.add_argument("--keep-tree", type=Path, default=None)
    parser.add_argument("--cc", default="gcc")
    parser.add_argument("--media-public-key", type=Path, default=None,
                        help="trusted Ed25519 repository PUBLIC key to embed in installer initramfs")
    parser.add_argument("--mode", choices=("smoke", "installer", "installed"), default="smoke")
    parser.add_argument("--lab-autoinstall", action="store_true",
                        help="enable the fixed-account autoinstall path on isolated test media")
    parser.add_argument("--no-payload", action="store_true")
    parser.add_argument("--no-install-image", action="store_true")
    parser.add_argument("--embed-install-image", action="store_true")
    parser.add_argument("--hyperv-vhdx", type=Path, default=None)
    parser.add_argument("--no-hyperv-vhdx", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.set_defaults(func=command_build)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except (BootIsoError, subprocess.CalledProcessError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
