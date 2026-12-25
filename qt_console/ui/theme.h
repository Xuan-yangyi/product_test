#pragma once

#include <QString>

class QApplication;

// Dark design tokens copied from the main Vue console
// (frontend/src/styles/variables.css) so the native console looks identical.
namespace Theme {

constexpr const char *BgPrimary = "#1a1a2e";
constexpr const char *BgSecondary = "#16213e";
constexpr const char *BgCard = "#0f3460";
constexpr const char *BgInput = "#1a1a2e";
constexpr const char *Border = "#2a2a4a";
constexpr const char *Accent = "#409eff";
constexpr const char *AccentHover = "#66b1ff";
constexpr const char *Success = "#67c23a";
constexpr const char *Warning = "#e6a23c";
constexpr const char *Danger = "#f56c6c";
constexpr const char *Info = "#909399";
constexpr const char *TextPrimary = "#e0e0e0";
constexpr const char *TextSecondary = "#b9c6de";
constexpr const char *ScrollbarThumb = "#3a3a5a";

// Widths used by the shell.
constexpr int NavWidth = 216;
constexpr int NavCollapsedWidth = 80;
constexpr int StatusBarHeight = 36;
constexpr int ContentPadding = 20;
constexpr int CardRadius = 4;

QString styleSheet();
void apply(QApplication &app);

}  // namespace Theme
