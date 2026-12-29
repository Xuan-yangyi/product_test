#pragma once

#include <QString>

// 控制台崩溃兜底：捕获 SIGSEGV/SIGBUS 等致命信号，先写诊断日志（时间、信号、
// 页面、最近操作），再恢复默认信号处理并重新触发，保证 core dump 仍按
// /proc/sys/kernel/core_pattern 生成。
namespace CrashGuard {

// 默认日志：/data/product_test/log/console-crash.log（不可写时依次回退到
// /data/console-crash.log、/tmp/product-test-console-crash.log、stderr）。
// 可通过 PT_CONSOLE_CRASH_LOG 或参数覆盖（单测用）。
void install(const QString &logPath = QString());
QString logPath();

// 信号处理器只做 async-signal-safe 的 write()，页面/最近操作通过固定大小的
// seqlock 环形缓冲传递，无需锁或堆分配。
void setPage(const QString &page);
void recordAction(const QString &action);

}  // namespace CrashGuard
