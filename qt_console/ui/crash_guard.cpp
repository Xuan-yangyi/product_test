#include "ui/crash_guard.h"

#include <QDebug>
#include <QDir>
#include <QFileInfo>

#include <atomic>
#include <cerrno>
#include <cstdint>
#include <cstring>
#include <ctime>

#include <fcntl.h>
#include <signal.h>
#include <sys/syscall.h>
#include <sys/types.h>
#include <ucontext.h>
#include <unistd.h>

namespace {

constexpr int kMaxActions = 24;
constexpr int kActionLen = 160;
constexpr int kPageLen = 96;

struct ActionSlot {
  std::atomic<uint32_t> seq{0};
  char text[kActionLen] = {0};
};

std::atomic<uint64_t> g_actionCount{0};
ActionSlot g_actions[kMaxActions];

std::atomic<uint32_t> g_pageSeq{0};
char g_page[kPageLen] = {0};

int g_fd = -1;
char g_activePath[512] = {0};
bool g_installed = false;
volatile sig_atomic_t g_inHandler = 0;

alignas(16) char g_altStack[64 * 1024];

const char *kFallbackPaths[] = {
    "/data/console-crash.log",
    "/tmp/product-test-console-crash.log",
};

int openLog(const char *path) {
  if (!path || !*path) return -1;
  return ::open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0644);
}

void writeAll(int fd, const char *data, size_t len) {
  if (fd < 0 || len == 0) return;
  size_t off = 0;
  while (off < len) {
    const ssize_t n = ::write(fd, data + off, len - off);
    if (n <= 0) {
      if (n < 0 && errno == EINTR) continue;
      break;
    }
    off += static_cast<size_t>(n);
  }
}

void writeStr(int fd, const char *text) {
  if (!text) return;
  writeAll(fd, text, std::strlen(text));
}

struct LineBuf {
  char data[1024];
  size_t len = 0;

  void ch(char c) {
    if (len + 1 < sizeof(data)) data[len++] = c;
  }
  void str(const char *s) {
    if (!s) return;
    while (*s && len + 1 < sizeof(data)) data[len++] = *s++;
  }
  void dec(long long value) {
    char tmp[32];
    int n = 0;
    unsigned long long v;
    if (value < 0) {
      ch('-');
      v = static_cast<unsigned long long>(-(value + 1)) + 1;
    } else {
      v = static_cast<unsigned long long>(value);
    }
    do {
      tmp[n++] = static_cast<char>('0' + (v % 10));
      v /= 10;
    } while (v && n < static_cast<int>(sizeof(tmp)));
    while (n > 0) ch(tmp[--n]);
  }
  void hex(uint64_t value) {
    static const char *digits = "0123456789abcdef";
    char tmp[16];
    int n = 0;
    do {
      tmp[n++] = digits[value & 0xf];
      value >>= 4;
    } while (value && n < 16);
    str("0x");
    while (n > 0) ch(tmp[--n]);
  }
  void pad2(unsigned value) {
    ch(static_cast<char>('0' + (value / 10) % 10));
    ch(static_cast<char>('0' + value % 10));
  }
  void flush(int fd) {
    writeAll(fd, data, len);
    len = 0;
  }
};

void civilFromDays(long long z, int *year, unsigned *month, unsigned *day) {
  z += 719468;
  const long long era = (z >= 0 ? z : z - 146096) / 146097;
  const unsigned doe = static_cast<unsigned>(z - era * 146097);
  const unsigned yoe =
      (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
  const long long y = static_cast<long long>(yoe) + era * 400;
  const unsigned doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
  const unsigned mp = (5 * doy + 2) / 153;
  const unsigned d = doy - (153 * mp + 2) / 5 + 1;
  const unsigned m = mp + (mp < 10 ? 3 : 9);
  *year = static_cast<int>(y + (m <= 2));
  *month = m;
  *day = d;
}

void appendUtcTime(LineBuf &line) {
  struct timespec ts {};
  clock_gettime(CLOCK_REALTIME, &ts);
  long long sec = static_cast<long long>(ts.tv_sec);
  long long days = sec / 86400;
  long long rem = sec % 86400;
  if (rem < 0) {
    rem += 86400;
    --days;
  }
  int year = 1970;
  unsigned month = 1, day = 1;
  civilFromDays(days, &year, &month, &day);
  line.dec(year);
  line.ch('-');
  line.pad2(month);
  line.ch('-');
  line.pad2(day);
  line.ch('T');
  line.pad2(static_cast<unsigned>(rem / 3600));
  line.ch(':');
  line.pad2(static_cast<unsigned>((rem % 3600) / 60));
  line.ch(':');
  line.pad2(static_cast<unsigned>(rem % 60));
  line.ch('Z');
  line.str(" (epoch ");
  line.dec(sec);
  line.ch(')');
}

const char *signalName(int sig) {
  switch (sig) {
    case SIGSEGV: return "SIGSEGV";
    case SIGBUS: return "SIGBUS";
    case SIGABRT: return "SIGABRT";
    case SIGFPE: return "SIGFPE";
    case SIGILL: return "SIGILL";
    default: return "SIGNAL";
  }
}

void appendContext(int fd, int sig, const siginfo_t *info, const void *uctx) {
  LineBuf line;
  line.str("----- product-test-console crash @ ");
  appendUtcTime(line);
  line.ch('\n');
  line.str("signal=");
  line.str(signalName(sig));
  line.ch('(');
  line.dec(sig);
  line.str(") si_code=");
  line.dec(info ? info->si_code : 0);
  line.str(" fault_addr=");
  line.hex(info ? reinterpret_cast<uint64_t>(info->si_addr) : 0);
  line.ch('\n');
  line.str("pid=");
  line.dec(static_cast<long long>(::getpid()));
  line.str(" tid=");
  line.dec(static_cast<long long>(::syscall(SYS_gettid)));
  const auto *uc = static_cast<const ucontext_t *>(uctx);
#if defined(__aarch64__)
  if (uc) {
    line.str(" pc=");
    line.hex(static_cast<uint64_t>(uc->uc_mcontext.pc));
    line.str(" lr=");
    line.hex(static_cast<uint64_t>(uc->uc_mcontext.regs[30]));
    line.str(" sp=");
    line.hex(static_cast<uint64_t>(uc->uc_mcontext.sp));
  }
#elif defined(__x86_64__)
  if (uc) {
    line.str(" pc=");
    line.hex(static_cast<uint64_t>(uc->uc_mcontext.gregs[REG_RIP]));
    line.str(" sp=");
    line.hex(static_cast<uint64_t>(uc->uc_mcontext.gregs[REG_RSP]));
  }
#endif
  line.ch('\n');
  line.str("page: ");
  // page string uses a seqlock; best-effort snapshot (never crashes on torn read)
  for (int attempt = 0; attempt < 3; ++attempt) {
    const uint32_t s1 = g_pageSeq.load(std::memory_order_acquire);
    if (s1 & 1u) continue;
    char pageCopy[kPageLen] = {0};
    std::memcpy(pageCopy, g_page, sizeof(pageCopy) - 1);
    const uint32_t s2 = g_pageSeq.load(std::memory_order_acquire);
    if (s1 == s2) {
      line.str(pageCopy[0] ? pageCopy : "(unknown)");
      break;
    }
  }
  line.ch('\n');
  line.str("recent actions (oldest -> newest):\n");
  line.flush(fd);

  const uint64_t total = g_actionCount.load(std::memory_order_acquire);
  const uint64_t available =
      total < static_cast<uint64_t>(kMaxActions) ? total : kMaxActions;
  const uint64_t first = total - available;
  for (uint64_t i = first; i < total; ++i) {
    ActionSlot &slot = g_actions[i % kMaxActions];
    char copy[kActionLen] = {0};
    bool ok = false;
    for (int attempt = 0; attempt < 3; ++attempt) {
      const uint32_t s1 = slot.seq.load(std::memory_order_acquire);
      if (s1 & 1u) continue;
      std::memcpy(copy, slot.text, sizeof(copy) - 1);
      const uint32_t s2 = slot.seq.load(std::memory_order_acquire);
      if (s1 == s2) {
        ok = true;
        break;
      }
    }
    LineBuf item;
    item.str("  - ");
    item.str(ok ? copy : "(torn)");
    item.ch('\n');
    item.flush(fd);
  }
  LineBuf tail;
  tail.str("----- end crash report -----\n");
  tail.flush(fd);
  ::fsync(fd);
}

void crashHandler(int sig, siginfo_t *info, void *uctx) {
  const int savedErrno = errno;
  if (g_inHandler) {
    // 处理器内部再次崩溃：直接恢复默认处理，交给内核生成 core。
    struct sigaction dfl;
    std::memset(&dfl, 0, sizeof(dfl));
    dfl.sa_handler = SIG_DFL;
    sigemptyset(&dfl.sa_mask);
    sigaction(sig, &dfl, nullptr);
    ::kill(::getpid(), sig);
    ::_exit(128 + sig);
  }
  g_inHandler = 1;
  if (g_fd >= 0) appendContext(g_fd, sig, info, uctx);

  // 恢复默认信号处理并重新触发当前信号，让 kernel 按 core_pattern
  // （/data/core/core.%e.%p.%t）落 core；即使 core 被禁用也以原信号退出，
  // systemd 会按 Restart=always 重启控制台。
  struct sigaction dfl;
  std::memset(&dfl, 0, sizeof(dfl));
  dfl.sa_handler = SIG_DFL;
  sigemptyset(&dfl.sa_mask);
  sigaction(sig, &dfl, nullptr);
  sigset_t unblock;
  sigemptyset(&unblock);
  sigaddset(&unblock, sig);
  sigprocmask(SIG_UNBLOCK, &unblock, nullptr);
  ::kill(::getpid(), sig);
  _exit(128 + sig);
  (void)savedErrno;
}

}  // namespace

namespace CrashGuard {

void install(const QString &logPath) {
  if (g_installed) return;
  g_installed = true;

  QString primary = logPath;
  if (primary.isEmpty()) {
    const QByteArray env = qgetenv("PT_CONSOLE_CRASH_LOG");
    if (!env.isEmpty()) primary = QString::fromLocal8Bit(env);
  }
  if (primary.isEmpty())
    primary = QStringLiteral("/data/product_test/log/console-crash.log");

  if (logPath.isEmpty()) {
    const QFileInfo fi(primary);
    if (!fi.dir().exists()) QDir().mkpath(fi.absolutePath());
  }
  const QByteArray primaryUtf8 = primary.toLocal8Bit();
  int fd = openLog(primaryUtf8.constData());
  std::strncpy(g_activePath, primaryUtf8.constData(),
               sizeof(g_activePath) - 1);
  if (fd < 0 && logPath.isEmpty()) {
    // 部署时若 log 目录仍属 root，尝试让启动脚本预先创建/授权的备用路径。
    fd = openLog("/data/console-crash.log");
    if (fd >= 0) {
      std::strncpy(g_activePath, "/data/console-crash.log",
                   sizeof(g_activePath) - 1);
    }
  }
  if (fd < 0) {
    for (const char *path : kFallbackPaths) {
      fd = openLog(path);
      if (fd >= 0) {
        std::strncpy(g_activePath, path, sizeof(g_activePath) - 1);
        break;
      }
    }
  }
  if (fd < 0) {
    // 最后兜底：stderr 由 systemd 追加到 product-test-console.log。
    fd = STDERR_FILENO;
    std::strncpy(g_activePath, "(stderr)", sizeof(g_activePath) - 1);
  }
  g_fd = fd;

  static bool altInstalled = false;
  if (!altInstalled) {
    stack_t ss;
    std::memset(&ss, 0, sizeof(ss));
    ss.ss_sp = g_altStack;
    ss.ss_size = sizeof(g_altStack);
    ss.ss_flags = 0;
    sigaltstack(&ss, nullptr);
    altInstalled = true;
  }

  const int sigList[] = {SIGSEGV, SIGBUS, SIGABRT, SIGFPE, SIGILL};
  for (int sig : sigList) {
    struct sigaction sa;
    std::memset(&sa, 0, sizeof(sa));
    sa.sa_sigaction = crashHandler;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = SA_SIGINFO | SA_ONSTACK | SA_RESETHAND;
    sigaction(sig, &sa, nullptr);
  }
  qInfo().noquote() << "CrashGuard: crash log ->" << QString::fromLocal8Bit(g_activePath);
}

QString logPath() { return QString::fromLocal8Bit(g_activePath); }

void setPage(const QString &page) {
  const QByteArray utf8 = page.toUtf8();
  const uint32_t seq = g_pageSeq.load(std::memory_order_relaxed);
  g_pageSeq.store(seq + 1, std::memory_order_release);
  std::memset(g_page, 0, sizeof(g_page));
  const int n = qMin(utf8.size(), static_cast<int>(sizeof(g_page) - 1));
  if (n > 0) std::memcpy(g_page, utf8.constData(), static_cast<size_t>(n));
  g_pageSeq.store(seq + 2, std::memory_order_release);
}

void recordAction(const QString &action) {
  const QByteArray utf8 = action.toUtf8();
  const uint64_t idx =
      g_actionCount.fetch_add(1, std::memory_order_relaxed);
  ActionSlot &slot = g_actions[idx % kMaxActions];
  const uint32_t seq = slot.seq.load(std::memory_order_relaxed);
  slot.seq.store(seq + 1, std::memory_order_release);
  std::memset(slot.text, 0, sizeof(slot.text));
  int n = qMin(utf8.size(), static_cast<int>(sizeof(slot.text) - 1));
  if (n > 0) std::memcpy(slot.text, utf8.constData(), static_cast<size_t>(n));
  // 单行化，防止日志里出现换行破坏结构
  for (int i = 0; i < n; ++i) {
    if (slot.text[i] == '\n' || slot.text[i] == '\r') slot.text[i] = ' ';
  }
  slot.seq.store(seq + 2, std::memory_order_release);
}

}  // namespace CrashGuard
