# 原生 Qt 控制台对齐 main 主线 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 `qt_console` 原生 Qt 控制台从“生产测试 MVP”扩展到与 main 主线 Vue 产测界面完整功能对齐，并复刻 main 的暗色 UI 风格。

**Architecture:** 保留一个 `MainWindow` 作为壳层，左侧 `NavMenu` + 顶部 `StatusBar` + 中央 `QStackedWidget`。每个业务页是一个独立的 `PageWidget`，只通过扩展后的 `ApiClient` 调用现有 FastAPI `/api/v1` 接口。所有页面共享 `Theme`/`ui/widgets` 的暗色设计系统。视频页独立使用 DRM/BMCV，采用双缓冲消除闪烁。

**Tech Stack:** C++17、Qt 5.15 Widgets/Network、libdrm、BMCV/FFmpeg（`PT_WITH_BMCV=ON`）、CMake、FastAPI 后端、aarch64 Docker 交叉编译。

**Spec:** main 参考仓库 `/media/cvitek2/martin.xuan/edge_sdk/product_test_main`，commit `182b2ab`；重点参考 `frontend/src/views/*.vue`、`frontend/src/components/*.vue`、`frontend/src/styles/*.css`、`backend/api/*.py`。

---

## Global Constraints

- 开发仓库：`/media/cvitek2/martin.xuan/edge_sdk/product_test/product_test`，从 `feature/qt-native-console-v2` 派生 `feature/qt-main-parity`。
- main 参考仓库只读，不要修改；所有原生代码只改 `qt_console/` 和必要的 `qt_console/CMakeLists.txt`。
- 后端已有接口优先复用；只有字段缺失/405 等兼容问题才允许在 `backend/` 做最小修复，且必须单独提交。
- UI 颜色必须使用 main 的 token：`#1a1a2e`/`#16213e`/`#0f3460`/`#2a2a4a`/`#409eff`/`#67c23a`/`#e6a23c`/`#f56c6c`/`#909399`/`#e0e0e0`/`#b9c6de`。
- 左侧导航宽度 200px，状态栏 36px，内容区 padding 20px，卡片圆角 4px，字体优先 `Microsoft YaHei`/`PingFang SC`。
- 所有网络请求必须异步，不得阻塞 GUI 线程；页面必须有 loading、empty、error 三种状态。
- 所有页面在 1920x1080 全屏下可用；最小支持 1280x720。
- 所有构建必须在服务器 aarch64 Docker 内完成，禁止在 SE9 上编译。
- 每个任务结束前必须 `cmake --build` 通过，并提交独立 commit；提交信息用 `feat(qt-console): ...` 或 `fix(qt-console): ...`。
- 不修改 `qt_console/product-test-console.service` 的部署路径、`Environment=QT_QPA_PLATFORM=eglfs` 和 runtime-libs 隔离策略，除非任务明确要求。
- 不把构建产物 `dist-bmcv/` 提交进 git。

---

## File Structure

**Create**
- `qt_console/ui/theme.h/.cpp` — 颜色常量、QSS、字体、应用入口。
- `qt_console/ui/widgets.h/.cpp` — `PageHeader`、`Card`、`StatusTag`、`EmptyState`、`SectionTitle`、`Toast`、`DataTable`。
- `qt_console/ui/nav_menu.h/.cpp` — 左侧导航 + 产品线切换。
- `qt_console/ui/status_bar.h/.cpp` — 顶部状态栏（系统、串口、运行中、时间）。
- `qt_console/ui/product_line.h/.cpp` — `Athena2`/`X2`/`SM13` 枚举与 QSettings 持久化。
- `qt_console/pages/page_widget.h/.cpp` — 页面基类。
- `qt_console/pages/production_page.h/.cpp`
- `qt_console/pages/interface_page.h/.cpp`
- `qt_console/pages/aging_page.h/.cpp`
- `qt_console/pages/results_page.h/.cpp`
- `qt_console/pages/result_detail_page.h/.cpp`
- `qt_console/pages/oem_page.h/.cpp`
- `qt_console/pages/sn_capture_page.h/.cpp`
- `qt_console/pages/idh_page.h/.cpp`
- `qt_console/pages/config_page.h/.cpp`
- `qt_console/pages/camera_page.h/.cpp`
- `qt_console/pages/device_page.h/.cpp`
- `qt_console/pages/product_model_page.h/.cpp`
- `qt_console/pages/ai_report_page.h/.cpp`
- `qt_console/ui/dialogs.h/.cpp` — `OemPickerDialog`、`InteractDialog`、`ConfirmDialog`、`UploadDialog`。
- `qt_console/ui/charts.h/.cpp` — `SparklineWidget`、`TemperatureChart`、`LoopTimingChart`。
- `qt_console/tests/CMakeLists.txt`、`qt_console/tests/test_theme.cpp`、`qt_console/tests/test_api_client.cpp`。

**Modify**
- `qt_console/CMakeLists.txt` — 增加 `ui/`、`pages/`、`tests/`。
- `qt_console/api_client.h/.cpp` — PUT/DELETE、multipart、download、query。
- `qt_console/main_window.h/.cpp` — 壳层、导航、页面注册、产品线。
- `qt_console/main.cpp` — 应用主题、窗口尺寸。
- `qt_console/video/bmcv_video_source.cpp` — 双缓冲、闪烁修复。
- `qt_console/video/drm_bmcv_presenter.h/.cpp` — 双 buffer 支持（如采用内部双缓冲方案）。
- `qt_console/README.md`、`qt_console/VIDEO_BMCV.md` — 更新功能和视频说明。

---

## Parallel Workstreams

| Workstream | 任务 | 负责页面 | 文件所有权 |
|---|---|---|---|
| A | 5, 6 | 生产测试 + 共享弹窗 | `main_window.*`, `pages/production_page.*`, `ui/dialogs.*` |
| B | 7, 8 | 接口测试 + 老化测试 | `pages/interface_page.*`, `pages/aging_page.*`, `ui/charts.*` |
| C | 9, 15 | 结果/详情/AI + 设备 + 产品型号 | `pages/results_page.*`, `result_detail_page.*`, `ai_report_page.*`, `device_page.*`, `product_model_page.*` |
| D | 10, 11, 12 | OEM + SN 抓拍 + IDH | `pages/oem_page.*`, `sn_capture_page.*`, `idh_page.*` |
| E | 13 | 配置管理 | `pages/config_page.*` |
| F | 14 | 调机预览 + 视频闪烁 | `pages/camera_page.*`, `video/*` |

**并行规则**
- 1–4 必须先做，产出 `Theme`、`PageWidget`、`NavMenu`、`ApiClient` 接口；之后 A–F 才能并行。
- 每个 subagent 使用独立 worktree，例如：
  ```bash
  git worktree add /tmp/qt_parity_b -b agent/qt-parity-b feature/qt-main-parity
  ```
- 每个 agent 只修改自己表格里的文件；共享文件只由 A 或集成者修改。
- 每个 agent 返回：改动文件、编译命令、测试结果、未完成项、截图（若有）。
- 集成顺序：A（壳层/生产）→ B/D/C/E 并行合入 → F（视频）→ 集成 QA。

---

### Task 0: 基线、提交当前相机修复、创建并行分支

**Files:**
- Modify: git 工作区
- Create: `/tmp/qt_parity_*` worktrees（不提交）

**Interfaces:**
- Consumes: 当前 `feature/qt-native-console-v2` 工作区
- Produces: `feature/qt-main-parity` 分支，干净基线

- [ ] **Step 1: 检查当前改动**

Run:
```bash
cd /media/cvitek2/martin.xuan/edge_sdk/product_test/product_test
git status --short
git diff --stat
```

Expected: 看到 `qt_console/main_window.cpp`、`video/*`、`VIDEO_BMCV.md`、`.gitignore`、`product-test-console.service` 的改动。

- [ ] **Step 2: 先完成/验证当前相机修复**

当前 `bmcv_video_source.cpp` 有双缓冲改动。先确保能编译：
```bash
./qt_console/build_aarch64_bmcv.sh
```
如果失败，优先修 `presentIndex` 作用域/goto 初始化问题，直到输出 `built: .../dist-bmcv/product-test-console`。

- [ ] **Step 3: 提交相机修复**

```bash
git add qt_console/main_window.cpp qt_console/main_window.h \
  qt_console/video/bmcv_video_source.cpp \
  qt_console/video/drm_bmcv_presenter.cpp qt_console/video/drm_bmcv_presenter.h \
  qt_console/VIDEO_BMCV.md .gitignore
git commit -m "fix(qt-console): stabilize camera preview and DRM overlay"
```
注意：`product-test-console.service` 的 `QT_QPA_EGLFS_KMS_ATOMIC` 删除如果属于当前工作区改动，也一起提交并说明原因。

- [ ] **Step 4: 创建主分支**

```bash
git switch -c feature/qt-main-parity
```

- [ ] **Step 5: 创建 worktrees**

```bash
git worktree add /tmp/qt_parity_a -b agent/qt-parity-a feature/qt-main-parity
git worktree add /tmp/qt_parity_b -b agent/qt-parity-b feature/qt-main-parity
git worktree add /tmp/qt_parity_c -b agent/qt-parity-c feature/qt-main-parity
git worktree add /tmp/qt_parity_d -b agent/qt-parity-d feature/qt-main-parity
git worktree add /tmp/qt_parity_e -b agent/qt-parity-e feature/qt-main-parity
git worktree add /tmp/qt_parity_f -b agent/qt-parity-f feature/qt-main-parity
git worktree list
```

- [ ] **Step 6: Commit 计划文件**

```bash
git add docs/superpowers/plans/2026-12-22-qt-main-parity.md
git commit -m "docs(qt-console): add main parity implementation plan"
```

---

### Task 1: 暗色 Theme + 共享控件

**Files:**
- Create: `qt_console/ui/theme.h`, `qt_console/ui/theme.cpp`
- Create: `qt_console/ui/widgets.h`, `qt_console/ui/widgets.cpp`
- Create: `qt_console/tests/CMakeLists.txt`, `qt_console/tests/test_theme.cpp`
- Modify: `qt_console/CMakeLists.txt`, `qt_console/main.cpp`

**Interfaces:**
- Produces:
  ```cpp
  namespace Theme {
  constexpr const char *BgPrimary = "#1a1a2e";
  constexpr const char *BgSecondary = "#16213e";
  constexpr const char *BgCard = "#0f3460";
  constexpr const char *BgInput = "#1a1a2e";
  constexpr const char *Border = "#2a2a4a";
  constexpr const char *Accent = "#409eff";
  constexpr const char *Success = "#67c23a";
  constexpr const char *Warning = "#e6a23c";
  constexpr const char *Danger = "#f56c6c";
  constexpr const char *Info = "#909399";
  constexpr const char *TextPrimary = "#e0e0e0";
  constexpr const char *TextSecondary = "#b9c6de";
  QString styleSheet();
  void apply(QApplication &app);
  }
  ```
  ```cpp
  class PageHeader : public QWidget { public: PageHeader(const QString &title, QWidget *parent=nullptr); void setSubtitle(const QString &); void addAction(QWidget *); };
  class Card : public QFrame { public: explicit Card(const QString &title = QString(), QWidget *parent=nullptr); QVBoxLayout *body(); void setTitle(const QString &); };
  class StatusTag : public QLabel { public: enum Kind { Info, Success, Warning, Danger }; StatusTag(Kind kind, const QString &text, QWidget *parent=nullptr); void setKind(Kind); };
  class EmptyState : public QWidget { public: EmptyState(const QString &text, QWidget *parent=nullptr); };
  class DataTable : public QTableWidget { public: explicit DataTable(QWidget *parent=nullptr); void setHeaders(const QStringList &); void setRowCountSafe(int); };
  ```

- [ ] **Step 1: 写失败测试**

`qt_console/tests/test_theme.cpp`：
```cpp
#include <QtTest>
#include "ui/theme.h"
class TestTheme : public QObject { Q_OBJECT
 private slots:
  void tokensMatchMain() {
    QCOMPARE(QString(Theme::BgPrimary), QString("#1a1a2e"));
    QCOMPARE(QString(Theme::Accent), QString("#409eff"));
  }
  void styleSheetContainsCoreRules() {
    const QString qss = Theme::styleSheet();
    QVERIFY(qss.contains("QTableWidget"));
    QVERIFY(qss.contains("#0f3460"));
  }
};
QTEST_APPLESS_MAIN(TestTheme)
#include "test_theme.moc"
```

- [ ] **Step 2: 运行测试确认失败**

Run:
```bash
cmake -S qt_console -B qt_console/build-test -DPT_BUILD_TESTS=ON
cmake --build qt_console/build-test --target test_theme
```
Expected: 找不到 `ui/theme.h` 或链接失败。

- [ ] **Step 3: 实现 Theme**

`theme.cpp` 生成完整 QSS，至少覆盖：
```qss
QWidget { background: #1a1a2e; color: #e0e0e0; font-family: "Microsoft YaHei","PingFang SC"; font-size: 14px; }
QFrame#card { background: #0f3460; border: 1px solid #2a2a4a; border-radius: 4px; }
QLabel#pageTitle { font-size: 22px; font-weight: bold; color: #e0e0e0; }
QLabel#muted { color: #b9c6de; }
QPushButton { background: #16213e; color: #e0e0e0; border: 1px solid #2a2a4a; border-radius: 4px; padding: 5px 12px; }
QPushButton:hover { border-color: #409eff; color: #ffffff; }
QPushButton#primary { background: #409eff; border-color: #409eff; color: #ffffff; }
QPushButton#danger { background: #f56c6c; border-color: #f56c6c; color: #ffffff; }
QLineEdit, QComboBox, QSpinBox, QTextEdit, QPlainTextEdit { background: #1a1a2e; color: #e0e0e0; border: 1px solid #2a2a4a; border-radius: 4px; padding: 4px 8px; }
QTableWidget { background: #0f3460; alternate-background-color: #132d54; gridline-color: #2a2a4a; border: 1px solid #2a2a4a; }
QHeaderView::section { background: #16213e; color: #b9c6de; border: none; border-bottom: 1px solid #2a2a4a; padding: 6px; }
QTabWidget::pane { border: 1px solid #2a2a4a; }
QTabBar::tab { background: #16213e; color: #b9c6de; padding: 6px 14px; }
QTabBar::tab:selected { color: #409eff; border-bottom: 2px solid #409eff; }
QScrollBar:vertical { background: #1a1a2e; width: 6px; }
QScrollBar::handle:vertical { background: #3a3a5a; border-radius: 3px; }
```

- [ ] **Step 4: 实现共享控件**

- `PageHeader`：水平布局，标题 `objectName("pageTitle")`，右侧 `addAction()`。
- `Card`：`setObjectName("card")`，QVBoxLayout，顶部标题 `QLabel` + 分隔线，`body()` 返回内容布局。
- `StatusTag`：设置 `setProperty("tagKind", ...)`，QSS 中按 `QLabel[tagKind="success"]` 上色，背景用 15% 透明色、文字用 token 色。
- `DataTable`：`setAlternatingRowColors(true)`、`setSelectionBehavior(SelectRows)`、`horizontalHeader()->setStretchLastSection(true)`。
- `EmptyState`：居中灰色文字，页面上无数据时显示。

- [ ] **Step 5: 接入 main.cpp**

```cpp
#include "ui/theme.h"
// QApplication app(argc, argv);
Theme::apply(app);
```

- [ ] **Step 6: 运行测试通过**

Run:
```bash
cmake --build qt_console/build-test --target test_theme
./qt_console/build-test/tests/test_theme
```
Expected: `Totals: 2 passed, 0 failed`.

- [ ] **Step 7: Commit**

```bash
git add qt_console/ui/theme.* qt_console/ui/widgets.* qt_console/tests qt_console/CMakeLists.txt qt_console/main.cpp
git commit -m "feat(qt-console): add main-style dark theme and shared widgets"
```

---

### Task 2: 应用壳层、左侧导航、状态栏、产品线

**Files:**
- Create: `qt_console/ui/nav_menu.h/.cpp`
- Create: `qt_console/ui/status_bar.h/.cpp`
- Create: `qt_console/ui/product_line.h/.cpp`
- Create: `qt_console/pages/page_widget.h/.cpp`
- Modify: `qt_console/main_window.h/.cpp`, `qt_console/CMakeLists.txt`

**Interfaces:**
- Produces:
  ```cpp
  enum class Route { Production, Aging, InterfaceTest, Results, Oem, SnCapture, Camera, Idh, Config, Devices, ProductModel, AiReport };
  class PageWidget : public QWidget { Q_OBJECT
   public:
    explicit PageWidget(ApiClient *api, QWidget *parent=nullptr);
    virtual void activate() {}
    virtual void deactivate() {}
   signals:
    void statusMessage(const QString &text, bool error);
    void navigate(Route route, const QJsonObject &params);
   protected:
    ApiClient *api() const;
  };
  ```
  ```cpp
  class NavMenu : public QWidget { Q_OBJECT
   public:
    explicit NavMenu(QWidget *parent=nullptr);
    void setCurrent(Route);
    void setProductLine(ProductLine);
   signals:
    void routeSelected(Route);
    void productLineChanged(ProductLine);
  };
  class StatusBar : public QWidget { Q_OBJECT
   public:
    explicit StatusBar(ApiClient *api, QWidget *parent=nullptr);
   signals:
    void healthChanged(bool online, const QString &version);
  };
  ```

- [ ] **Step 1: 实现 ProductLine**

`product_line.h`：
```cpp
enum class ProductLine { Athena2, X2, SM13 };
QString productLineKey(ProductLine);
QString productLineLabel(ProductLine);
ProductLine productLineFromKey(const QString &);
```
默认 `SM13`，用 `QSettings("product-test", "qt-console")` 持久化。

- [ ] **Step 2: 实现 NavMenu**

布局：
- 宽度固定 200px，背景 `#16213e`，右边框 `#2a2a4a`。
- 顶部 56px 产品线下拉：`QToolButton` + `QMenu`，三项“Athena2 产测 / SE13 产测 / SM13 产测”。
- 菜单项按 main `NavMenu.vue` 顺序：
  - SM13 才显示“生产测试”
  - 老化测试、接口测试、测试结果、OEM 数据、SN 抓拍、调机预览、IDH 工单、配置管理
- 选中项左侧 3px `#409eff` 高亮，文字变亮。
- `routeSelected` 只发信号，不直接操作页面。

- [ ] **Step 3: 实现 StatusBar**

- 高度 36px，背景 `#16213e`，底部 1px `#2a2a4a`。
- 左侧：绿点/红点 + “系统正常/离线”，`串口: N 可用`，`运行中: N`。
- 右侧：`QTimer` 每秒刷新 `yyyy-MM-dd HH:mm:ss`。
- 数据来源：`../health` 每 10s；`devices/serials` 每 30s；`production/loop/tasks` 统计 `status=="running"` 数量。
- 轮询失败只把点变红，不弹窗。

- [ ] **Step 4: 改造 MainWindow 壳层**

```cpp
auto *central = new QWidget(this);
auto *root = new QHBoxLayout(central);
auto *nav = new NavMenu(central);
auto *mainArea = new QWidget(central);
auto *mainLayout = new QVBoxLayout(mainArea);
auto *status = new StatusBar(m_api, mainArea);
auto *stack = new QStackedWidget(mainArea);
mainLayout->addWidget(status);
mainLayout->addWidget(stack, 1);
root->addWidget(nav);
root->addWidget(mainArea, 1);
```

- 页面注册：
  ```cpp
  registerPage(Route::Production, new ProductionPage(m_api, this));
  registerPage(Route::Aging, new AgingPage(m_api, this));
  ...
  ```
- `navigate(Route, params)`：设置 `stack` 当前页，调用 `page->activate()`；`onShown` 统一刷新。
- 保存/恢复当前 Route 和产品线到 QSettings；启动默认 `Production`（SM13）或 `InterfaceTest`（非 SM13）。
- 删除旧 `buildUi()` 里的 header/task split；生产 UI 移入 Task 5 的 `ProductionPage`。

- [ ] **Step 5: 编译**

Run:
```bash
cmake -S qt_console -B qt_console/build -DCMAKE_BUILD_TYPE=Release
cmake --build qt_console/build -j$(nproc)
```
Expected: 成功；此时页面占位可显示。

- [ ] **Step 6: Commit**

```bash
git add qt_console/ui/nav_menu.* qt_console/ui/status_bar.* qt_console/ui/product_line.* qt_console/pages/page_widget.* qt_console/main_window.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add main-style shell navigation and status bar"
```

---

### Task 3: ApiClient 扩展（PUT/DELETE/multipart/download/query）

**Files:**
- Modify: `qt_console/api_client.h/.cpp`
- Create: `qt_console/tests/test_api_client.cpp`
- Modify: `qt_console/tests/CMakeLists.txt`

**Interfaces:**
- Produces:
  ```cpp
  void put(const QString &path, const QJsonObject &body, Callback cb);
  void del(const QString &path, Callback cb);
  void postMultipart(const QString &path,
                     const QMap<QString, QString> &fields,
                     const QString &fileField,
                     const QString &filePath,
                     Callback cb);
  void putMultipart(const QString &path,
                    const QMap<QString, QString> &fields,
                    const QString &fileField,
                    const QString &filePath,
                    Callback cb);
  void download(const QString &path, const QString &localPath,
                std::function<void(bool, const QString &)> cb);
  ```

- [ ] **Step 1: 写测试**

`test_api_client.cpp` 用 `QTcpServer` 起一个本地假 HTTP 服务，验证方法/路径/Content-Type：
```cpp
void putSendsBody() {
  // 启动 QTcpServer，accept 后读取请求头，返回 {"ok":true}
  ApiClient api("http://127.0.0.1:PORT/api/v1/");
  QSignalSpy spy(&api, &ApiClient::finished); // 如无 signal，用 QEventLoop + callback
  api.put("config/profiles/x/dts", {{"dts_type","a"}}, [&](auto, bool ok, auto){ QVERIFY(ok); });
}
```
若 ApiClient 没有 `finished` 信号，测试用 `QEventLoop` 等 callback，不要给生产类加测试专用信号。

- [ ] **Step 2: 扩展 send()**

`send()` 支持 method 字符串 `PUT`/`DELETE`：
```cpp
if (method == "GET") reply = m_nam->get(req);
else if (method == "PUT") reply = m_nam->put(req, body.toJson(QJsonDocument::Compact));
else if (method == "DELETE") reply = m_nam->deleteResource(req);
else reply = m_nam->post(req, body.toJson(QJsonDocument::Compact));
```
`DELETE` 返回空 body 时 `QJsonDocument::fromJson` 解析失败；`ok` 判断要允许 `raw.isEmpty()`：
```cpp
const bool jsonOk = raw.trimmed().isEmpty() || perr.error == QJsonParseError::NoError;
```

- [ ] **Step 3: multipart**

```cpp
auto *multi = new QHttpMultiPart(QHttpMultiPart::FormDataType);
for (auto it = fields.begin(); it != fields.end(); ++it) {
  QHttpPart part;
  part.setHeader(QNetworkRequest::ContentDispositionHeader,
                 QString("form-data; name=\"%1\"").arg(it.key()));
  part.setBody(it.value().toUtf8());
  multi->append(part);
}
auto *file = new QFile(filePath);
if (!file->open(QIODevice::ReadOnly)) { cb(QJsonDocument(), false, "open file failed"); delete file; delete multi; return; }
QHttpPart filePart;
filePart.setHeader(QNetworkRequest::ContentDispositionHeader,
                   QString("form-data; name=\"%1\"; filename=\"%2\"").arg(fileField, QFileInfo(filePath).fileName()));
filePart.setBodyDevice(file);
file->setParent(multi);
multi->append(filePart);
QNetworkRequest req(m_base.resolved(path));
auto *reply = m_nam->post(req, multi);
multi->setParent(reply);
```

- [ ] **Step 4: download**

`download()` 使用 `QNetworkReply::readyRead` 写 `QSaveFile`，完成时 commit；失败返回 error。CSV 导出和抓拍图片可以用它。

- [ ] **Step 5: 测试通过**

Run:
```bash
cmake --build qt_console/build-test --target test_api_client
./qt_console/build-test/tests/test_api_client
```
Expected: `Totals: ... 0 failed`.

- [ ] **Step 6: Commit**

```bash
git add qt_console/api_client.* qt_console/tests/test_api_client.cpp qt_console/tests/CMakeLists.txt
git commit -m "feat(qt-console): extend API client for PUT DELETE upload and download"
```

---

### Task 4: 页面注册、占位页、导航联通

**Files:**
- Create: `qt_console/pages/*.h/.cpp`（12 个页面的最小占位实现）
- Modify: `qt_console/main_window.cpp`, `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `PageWidget`, `Route`
- Produces: 每个页面类可实例化，`activate()` 可被调用

- [ ] **Step 1: 写占位页头**

每个页面头：
```cpp
class AgingPage : public PageWidget {
  Q_OBJECT
 public:
  explicit AgingPage(ApiClient *api, QWidget *parent = nullptr);
  void activate() override;
 private:
  void refresh();
};
```
`.cpp` 构造里放 `PageHeader` + `Card("开发中")`，`activate()` 调 `refresh()`，`refresh()` 暂时只设置空状态。

- [ ] **Step 2: 注册所有 Route**

在 `MainWindow` 构造中注册：
```cpp
registerPage(Route::Production, new ProductionPage(m_api, this));
registerPage(Route::Aging, new AgingPage(m_api, this));
registerPage(Route::InterfaceTest, new InterfacePage(m_api, this));
registerPage(Route::Results, new ResultsPage(m_api, this));
registerPage(Route::Oem, new OemPage(m_api, this));
registerPage(Route::SnCapture, new SnCapturePage(m_api, this));
registerPage(Route::Camera, new CameraPage(m_api, this));
registerPage(Route::Idh, new IdhPage(m_api, this));
registerPage(Route::Config, new ConfigPage(m_api, this));
registerPage(Route::Devices, new DevicePage(m_api, this));
registerPage(Route::ProductModel, new ProductModelPage(m_api, this));
registerPage(Route::AiReport, new AiReportPage(m_api, this));
```

- [ ] **Step 3: 导航联调**

点击每个菜单项，确认：
- `stack` 切换正确；
- `NavMenu` 高亮正确；
- `StatusBar` 不随页面切换消失；
- 窗口 1920x1080 无横向滚动。

- [ ] **Step 4: 编译 + 运行 smoke**

Run:
```bash
cmake --build qt_console/build -j$(nproc)
QT_QPA_PLATFORM=offscreen ./qt_console/build/product-test-console --windowed &
sleep 2
kill %1
```
Expected: 进程启动无 crash。

- [ ] **Step 5: Commit**

```bash
git add qt_console/pages qt_console/main_window.cpp qt_console/CMakeLists.txt
git commit -m "feat(qt-console): scaffold all main navigation pages"
```

---

### Task 5: 生产测试页（完整对齐 `ProductionTestView.vue`）

**Files:**
- Create: `qt_console/pages/production_page.h/.cpp`
- Modify: `qt_console/main_window.cpp`（删除旧生产 UI）
- Test: 手动 + `curl`

**Interfaces:**
- Consumes: `ApiClient`, `PageWidget`, `Card`, `DataTable`, `StatusTag`, `OemPickerDialog`, `InteractDialog`
- Produces: `ProductionPage::activate()`、`refresh()`、`startFlow()`、`abortFlow()`、`createLoopTask()`、`pauseTask()`、`resumeTask()`、`cancelTask()`

- [ ] **Step 1: 迁移现有生产 UI**

把 `main_window.cpp` 中的任务表、详情、日志、暂停/恢复/取消、`pollInteractions` 逻辑迁入 `ProductionPage`。保留现有字段和文案：
- 左列“工位准备”表单：产品线、u-boot IP、系统 IP、测试配置、SN、MAC、号池选号、固件、PRODUCT_TYPE/MODULE_TYPE、DTS_TYPE/恢复 DTS。
- 右列“工位循环任务”表：工位、状态、轮次、当前 SN/MAC、测试进度、当前步骤、PASS/FAIL、操作。
- 下方“流程状态”卡：6 步（准备/u-boot/启动检测/接口测试/恢复 DTS/完成）、进度 PASS/FAIL、错误、MD5。
- “接口测试进度”卡：进度条 + 状态。
- “实时日志”卡：`QPlainTextEdit`，最大 5000 行。

- [ ] **Step 2: 接口调用**

实现：
```cpp
// 初始化
api()->get("production/config", ...);
api()->get("production/firmware", ...);
api()->get("config/profiles", ...);
api()->get("oem/pool/sn", ...);
api()->get("oem/pool/mac", ...);

// 循环任务
api()->post("production/loop/tasks", body, ...); // 创建
api()->get("production/loop/tasks", ...);
api()->get("production/loop/tasks/" + id, ...);
api()->post("production/loop/tasks/" + id + "/pause", {}, ...);
api()->post("production/loop/tasks/" + id + "/resume", {}, ...);
api()->post("production/loop/tasks/" + id + "/cancel", {}, ...);

// 单次流程
api()->post("production/flow", body, ...);
api()->get("production/flow/" + id, ...);
api()->post("production/flow/" + id + "/abort", {}, ...);
```
字段名与 main `ProductionTestView.vue` 的 `form/taskForm` 完全一致：`line/test_type/uboot_ip/device_ip/profile/sn_id/mac_id/firmware/product_type/module_type/dts_type/restore_dts`；任务字段 `name/device_ip/firmware/profile/dts_type/restore_dts/max_cycles/max_consecutive_failures`。

- [ ] **Step 3: 定时器**

- 任务列表 3s；任务详情 2s；当前流程 2s；交互 2s；只在 `isVisible()` 时轮询。
- 页面 `deactivate()` 停止定时器，`activate()` 重启并刷新。
- 任务详情/流程结束只弹一次完成弹窗；用 `lastStatus` 防止重复。

- [ ] **Step 4: 新建任务/完成弹窗**

- 新建任务对话框宽 560px，字段同 main；0 轮次=不限。
- 完成弹窗：成功显示 SN0/SN1/MAC0/MAC1；失败显示失败阶段和错误。
- 手动交互弹窗复用 `InteractDialog`，支持 `confirm/text/select` 三种 action。

- [ ] **Step 5: 验收**

Run:
```bash
curl -s http://127.0.0.1:8099/api/v1/production/loop/tasks | head
QT_QPA_PLATFORM=offscreen ./qt_console/build/product-test-console --windowed &
```
手动：新建任务、暂停、恢复、取消、看详情、看日志；后端无 4xx/5xx。

- [ ] **Step 6: Commit**

```bash
git add qt_console/pages/production_page.* qt_console/main_window.cpp
git commit -m "feat(qt-console): complete production test page parity"
```

---

### Task 6: 共享弹窗（OEM 选号、交互、上传、确认）

**Files:**
- Create: `qt_console/ui/dialogs.h/.cpp`
- Test: 手动 + API

**Interfaces:**
- Produces:
  ```cpp
  class OemPickerDialog : public QDialog {
   public:
    OemPickerDialog(ApiClient *api, const QString &kind, QWidget *parent=nullptr);
    QJsonObject selected() const;
  };
  class InteractDialog : public QDialog {
   public:
    InteractDialog(const QJsonObject &request, QWidget *parent=nullptr);
    QJsonObject response() const;
  };
  class UploadDialog : public QDialog {
   public:
    UploadDialog(const QString &title, const QStringList &allowedSuffixes, QWidget *parent=nullptr);
    QString filePath() const;
  };
  ```

- [ ] **Step 1: OEM 选号弹窗**

- `kind` 为 `sn`/`mac`；`GET oem/pool/{kind}?status=unused&limit=500`。
- 表格列：ID、SN0/MAC0、SN1/MAC1、批次、状态。
- 支持按状态/批次过滤，双击/确定返回选中行；已使用/占用行禁用。
- 供生产测试、IDH、OEM 页复用。

- [ ] **Step 2: 交互弹窗**

读取 `request` 的 `action`/`prompt`/`options`：
- `confirm`：确定/取消；
- `text`：`QLineEdit`；
- `select`：`QComboBox`；
- `response()` 返回 `{"action": "...", "value": "..."}`。
- 超时/关闭按取消处理，但必须调用 `POST tests/{id}/interact` 的调用方决定。

- [ ] **Step 3: 上传弹窗**

`QFileDialog::getOpenFileName`，过滤后缀；返回路径，不自己上传，调用方用 `postMultipart`/`putMultipart`。

- [ ] **Step 4: 验收**

用 `curl` 确认 `oem/pool/sn` 返回，弹窗可选中并返回 JSON；编译通过。

- [ ] **Step 5: Commit**

```bash
git add qt_console/ui/dialogs.*
git commit -m "feat(qt-console): add shared OEM picker and interaction dialogs"
```

---

### Task 7: 接口测试页（对齐 `InterfaceTestView.vue`）

**Files:**
- Create: `qt_console/pages/interface_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `Card`, `StatusTag`
- Produces: 设备扫描、自动测试开关、用例勾选、启动/停止、DTS 配置、进度/日志

- [ ] **Step 1: 页面布局**

- 标题“接口测试”；SM13 显示“DTS 配置”按钮和“当前 DTS”。
- “IP 段扫描”卡：DHCP 开关、起始/结束 IP、扫描按钮、提示文字。
- “自动测试”卡：模板下拉、扫描范围、重置已测、开始/停止自动测试。
- 设备表：勾选、IP、设备类型、SDK 版本、状态、全选。
- “测试项目”卡：用例勾选列表（`test-types/{type}/cases`）。
- 底部进度/日志卡：`QProgressBar` + `QPlainTextEdit`。

- [ ] **Step 2: API**

```cpp
api()->get("devices/network/scan", ...);       // 扫描
api()->get("test-types", ...);
api()->get("test-types/sm13_interface_test/cases", ...);
api()->get("test-types/sm13_interface_test/show-config", ...);
api()->get("config/profiles", ...);
api()->post("tests", body, ...);               // 创建设备测试
api()->post("tests/" + id + "/start", {}, ...);
api()->post("tests/" + id + "/stop", {}, ...);
api()->get("tests/" + id, ...);
```
DTS：`GET/PUT config/profiles/{name}/dts`，字段 `dts_type`。

- [ ] **Step 3: 自动测试状态机**

- 未开始：扫描后按勾选设备逐个 `POST tests` + `start`。
- 运行中：每 2s 拉取当前测试；完成后从队列取下一个。
- 停止：`stop` 当前测试并清空队列。
- 已测集合保存在页面内（不持久化，与 main 一致“重置已测记录”）。

- [ ] **Step 4: 验收**

设备扫描至少显示本机/局域网可达设备；勾选用例后启动，进度和日志更新；停止后状态变 `stopped`。

- [ ] **Step 5: Commit**

```bash
git add qt_console/pages/interface_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add interface test page"
```

---

### Task 8: 老化测试页（对齐 `ClusterAgingView.vue`）

**Files:**
- Create: `qt_console/pages/aging_page.h/.cpp`
- Create: `qt_console/ui/charts.h/.cpp`（`TemperatureChart`、`LoopTimingChart`）
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `Card`
- Produces: IP 扫描、设备选择、老化参数、集群启动/停止、状态卡、温度/循环曲线

- [ ] **Step 1: 页面布局**

- “IP 段扫描”卡：起始/结束 IP、扫描、全选。
- 设备表：勾选、IP、设备类型、SDK 版本、状态。
- 老化参数：老化时间、循环次数、重启次数、写入 OEM、开始按钮。
- 集群状态卡：每台设备一张卡，显示状态、当前轮次、PASS/FAIL、启动/停止/恢复按钮。
- 图表卡：温度曲线、loop timing（用 QPainter 折线，横轴时间/轮次，纵轴值）。

- [ ] **Step 2: API**

```cpp
api()->post("tests/cluster", body, ...);
api()->post("tests/cluster/" + id + "/start", {}, ...);
api()->post("tests/cluster/" + id + "/stop", {}, ...);
api()->post("tests/cluster/" + id + "/resume", {}, ...);
api()->get("tests/cluster/" + id, ...);
api()->get("tests/cluster", ...);
api()->get("tests/" + testId + "/temperature", ...);
api()->get("tests/" + testId + "/loop-timing", ...);
api()->get("tests/" + testId + "/module-log/" + module, ...);
```

- [ ] **Step 3: 图表控件**

`TemperatureChart`：
- `setPoints(QVector<QPointF>)`；
- `paintEvent` 画背景 `#16213e`、网格 `#2a2a4a`、折线 `#409eff`、文字 `#b9c6de`；
- 无数据时由父页面显示 `EmptyState`。

- [ ] **Step 4: 验收**

启动 2 台设备老化，状态卡出现；停止后状态 `stopped`；温度接口有数据时曲线更新。

- [ ] **Step 5: Commit**

```bash
git add qt_console/pages/aging_page.* qt_console/ui/charts.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add aging test page and charts"
```

---

### Task 9: 测试结果 / 详情 / AI 报告（对齐 `TestResultsView.vue`、`ResultDetailView.vue`、`AiReportView.vue`）

**Files:**
- Create: `qt_console/pages/results_page.h/.cpp`
- Create: `qt_console/pages/result_detail_page.h/.cpp`
- Create: `qt_console/pages/ai_report_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `Card`, `QTextBrowser`
- Produces: 结果筛选/表格/CSV 导出、详情步骤/日志/syslog/AI、AI 报告页

- [ ] **Step 1: 结果列表**

筛选：序列号、测试类型、状态、批次、日期范围；按钮查询/导出 CSV/清空勾选。
表格列：测试ID、测试类型、产品型号、序列号、批次、状态、通过/失败、耗时、创建时间、操作。
API：
```cpp
api()->get("results?" + query, ...);
api()->get("results/statistics?" + query, ...);
api()->download("results/export/csv?" + query, savePath, ...);
api()->get("result-batches", ...);
```

- [ ] **Step 2: 详情页**

- 返回按钮 + 标题“测试详情”。
- 步骤表：`step_index/step_label/result/duration/message`。
- 日志 tabs：老化日志、系统日志、AI 分析。
- API：`results/{id}`、`results/{id}/logs`、`results/{id}/syslog`、`ai/summary/{kind}`。
- AI 分析用 `QTextBrowser` 显示 Markdown（Qt 支持有限，需用 `QTextDocument::setMarkdown`，失败则纯文本）。

- [ ] **Step 3: AI 报告**

- 路由参数 `reportId`；`GET ai/summary/report/{id}` 返回 Markdown。
- 顶部“返回结果页”“刷新”；内容 `QTextBrowser`。
- 404/过期显示 `EmptyState`：“报告不存在或已过期”。

- [ ] **Step 4: 验收**

结果列表能按 SN 查询；导出 CSV 可打开；详情 tabs 能加载；AI 报告不存在时不崩溃。

- [ ] **Step 5: Commit**

```bash
git add qt_console/pages/results_page.* qt_console/pages/result_detail_page.* qt_console/pages/ai_report_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add results detail and AI report pages"
```

---

### Task 10: OEM 数据页（对齐 `OemPoolView.vue`）

**Files:**
- Create: `qt_console/pages/oem_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `UploadDialog`, `OemPickerDialog`
- Produces: SN/MAC/绑定 三个 tab，导入、刷新、导出

- [ ] **Step 1: 页面布局**

- 标题“OEM 数据”。
- `QTabWidget`：SN 号池、MAC 号池、绑定关系。
- SN/MAC tab：
  - 上传 CSV、固定名导入、导入所选；
  - 表格列：ID、SN0/SN1（MAC0/MAC1）、状态、批次、使用时间；
  - 刷新。
- 绑定 tab：
  - 查询、导出 CSV；
  - 列：ID、SN0/SN1、MAC0/MAC1、PRODUCT_TYPE、MODULE_TYPE、DTS_TYPE、设备IP、操作员。

- [ ] **Step 2: API**

```cpp
api()->get("oem/pool/sn?limit=500", ...);
api()->get("oem/pool/mac?limit=500", ...);
api()->postMultipart("oem/import/sn", {}, "file", path, ...);
api()->postMultipart("oem/import/mac", {}, "file", path, ...);
api()->post("oem/import-from-dir", {{"kind","sn"}}, ...);
api()->get("oem/bindings", ...);
api()->download("oem/bindings/export.csv", savePath, ...);
```

- [ ] **Step 3: 导入弹窗**

`UploadDialog` 选 CSV 后，调用对应 multipart；成功刷新表格并在状态栏显示“导入 N 条”。失败弹窗显示后端 `detail`。

- [ ] **Step 4: 验收**

用一份小 CSV 导入 SN，表格出现；绑定 tab 能查询和导出；不修改数据库中的生产数据（测试用临时批次）。

- [ ] **Step 5: Commit**

```bash
git add qt_console/pages/oem_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add OEM pool and bindings page"
```

---

### Task 11: SN 抓拍页（对齐 `SnCaptureView.vue`）

**Files:**
- Create: `qt_console/pages/sn_capture_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`
- Produces: 按 SN/时间查询抓拍，缩略图/原图预览

- [ ] **Step 1: 页面布局**

- 顶部查询：SN、开始时间、结束时间、查询按钮。
- 表格：ID、SN、分数、抓拍时间、上传时间、图片。
- 图片列显示 160x90 缩略图；点击弹窗显示原图（`QDialog` + `QLabel` + `QScrollArea`）。

- [ ] **Step 2: API**

```cpp
api()->get("captures?" + query, ...); // total/items
// item.image_url 可能是 /api/v1/captures/{id}/image
api()->download("captures/" + id + "/image", tmpPath, ...); // 或 QNetworkAccessManager 直接取
```
实现 `ImageCache`：以 `id` 为 key 缓存 QPixmap，避免每次滚动重复下载。

- [ ] **Step 3: 验收**

查询有数据时缩略图显示；点击能看大图；无数据显示 `EmptyState`。

- [ ] **Step 4: Commit**

```bash
git add qt_console/pages/sn_capture_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add SN capture gallery page"
```

---

### Task 12: IDH 工单页（对齐 `IdhWorkOrderView.vue`）

**Files:**
- Create: `qt_console/pages/idh_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `Card`
- Produces: 配置保存、拉取工单、预览号段、导入 SN、释放号段、回填结果

- [ ] **Step 1: 布局**

- 配置卡：平台地址、工单号、产测码、产品线、自动回填、本机分段、序号、段长、回填后释放、启用对接、保存配置。
- 工单卡：拉取工单、预览号段、导入待测 SN、释放本机号段、回填测试结果。
- 物料明细 + SN 表格（可复制全部）。

- [ ] **Step 2: API**

```cpp
api()->get("idh/config", ...);
api()->post("idh/config", body, ...);
api()->post("idh/work-order", {{"order_no", ...}}, ...);
api()->get("idh/segment", ...);
api()->post("idh/import", ...);
api()->post("idh/release", ...);
api()->post("idh/fill", ...);
api()->get("idh/outbox", ...);
api()->post("idh/outbox/retry", ...);
```

- [ ] **Step 3: 验收**

保存配置后重新打开页面值保留；拉取工单有返回时物料明细显示；未配置平台地址时按钮禁用。

- [ ] **Step 4: Commit**

```bash
git add qt_console/pages/idh_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add IDH work order page"
```

---

### Task 13: 配置管理页（对齐 `ConfigManageView.vue`）

**Files:**
- Create: `qt_console/pages/config_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `UploadDialog`
- Produces: Profile CRUD、OEM 上传、DTS、测试选项、AI 配置、网络、存储

- [ ] **Step 1: 布局**

- 标题“配置管理” + 网络配置按钮 + 新建配置。
- 左侧 Profile 列表（`QListWidget`）；右侧 `QTabWidget`：
  - 配置详情：DTS 编辑器/保存、OEM 文件替换、测试选项勾选；
  - AI 配置：复用 `AiConfigPanel` 的字段（API 地址、模型、key 只显示不回显）；
  - 保存到存储。
- 新建配置对话框：配置名称 + OEM 文件。
- 网络配置对话框：eth0 地址/掩码/网关/DNS。

- [ ] **Step 2: API**

```cpp
api()->get("config/profiles", ...);
api()->postMultipart("config/profiles", {{"name",name}}, "oem_file", path, ...);
api()->get("config/profiles/" + name, ...);
api()->delete("config/profiles/" + name, ...);
api()->putMultipart("config/profiles/" + name + "/oem", {}, "oem_file", path, ...);
api()->put("config/profiles/" + name + "/dts", {{"dts_type", dts}}, ...);
api()->put("config/profiles/" + name + "/test-options", {{"test_options", obj}}, ...);
api()->get("config/network", ...);
api()->put("config/network", body, ...);
api()->get("config/storage", ...);
api()->put("config/storage", body, ...);
```

- [ ] **Step 3: 验收**

新建/删除 profile；DTS 保存；测试选项保存后重新加载保持；网络配置读取不破坏当前 SSH 连接（先只读验证，再测写）。

- [ ] **Step 4: Commit**

```bash
git add qt_console/pages/config_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add configuration management page"
```

---

### Task 14: 调机预览页 + 视频闪烁修复（对齐 `CameraPreviewView.vue`）

**Files:**
- Create: `qt_console/pages/camera_page.h/.cpp`
- Modify: `qt_console/video/bmcv_video_source.cpp`
- Modify: `qt_console/video/drm_bmcv_presenter.h/.cpp`（如采用 presenter 内部双缓冲）
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `PageWidget`, `BmcvVideoSource`
- Produces: 前/后/屏幕预览、亮度/对比度、最新抓拍、全屏、屏幕黑屏检查

- [ ] **Step 1: 双缓冲消除闪烁**

当前单 framebuffer 在 `bm_memcpy_s2d_partial` 写入时被扫描输出，导致撕裂/闪烁。采用双 presenter：
```cpp
struct Impl {
  DrmBmcvPresenter presenters[2];
  bm_image images[2] = {};
  bool imageCreated[2] = {false, false};
  int presentIndex = 0;
};
```
- `start()` 初始化两个 presenter，再创建两个 `bm_image` 并分别 attach。
- 每帧 `idx = presentIndex & 1`，写入 `presenters[idx]`，`present(images[idx])`，然后 `presentIndex ^= 1`。
- `cleanup` 销毁两个 image，关闭两个 presenter。
- 注意 goto 不能跨过 `int presentIndex` 初始化；把声明放在 `loop()` 顶部（`int frameCount=0; int presentIndex=0;`）。
- 如果双 presenter 初始化冲突，改为 `DrmBmcvPresenter` 内部双 FB，接口不变。

- [ ] **Step 2: 摄像头页面布局**

- 顶部工具栏：亮度/对比度滑块、档位（4K/1080p/720p/360p）、板子离线 tag/重连、调节帮助。
- 前/后两路卡片：`QLabel` 自定义 `VideoWidget` 显示 JPEG 帧，点击全屏。
- 屏幕（HDMI）卡片：显示 `/camera/screen/snapshot`，显示 `max/ratio/mean`。
- 底部最近抓拍：缩略图 + SN + 时间 + 分数，每 2s 刷新。

- [ ] **Step 3: 取流方案**

Qt 不具备 main 的 WebRTC 栈；按功能对齐采用 MJPEG/快照：
- 优先 `GET /api/v1/camera/stream?cam=front&res=720p`，用 `QNetworkAccessManager` 流式解析 `multipart/x-mixed-replace` 的 JPEG；
- 若 MJPEG 不可用，回退每 200ms `GET /api/v1/camera/snapshot?cam=front&res=720p&_t=...`；
- 屏幕用 `/camera/screen/snapshot`；屏幕检查用 `/camera/screen/check`。
- `VideoWidget` 使用 `QPainter` 双缓冲绘制，不在 `QLabel` 上直接 setPixmap（减少闪烁）。
- 分辨率切换 `GET /camera/resolution?res=...`。

- [ ] **Step 4: 验收**

- 点击“调机预览”显示前/后/屏幕三路（可用时）；亮度/对比度实时影响画面。
- 相机预览连续 5 分钟无闪烁/撕裂；停止再启动正常。
- 屏幕黑屏时 tag 显示“黑屏”，有画面显示“有画面”。
- CPU/内存记录：预览时 CPU 不应持续 100%；若仍高，在页面显示提示并保留后续 `bmcv_vdec` TODO。

- [ ] **Step 5: Commit**

```bash
git add qt_console/pages/camera_page.* qt_console/video/bmcv_video_source.cpp qt_console/video/drm_bmcv_presenter.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add camera preview page and double-buffered DRM output"
```

---

### Task 15: 设备管理 + 新建产品型号

**Files:**
- Create: `qt_console/pages/device_page.h/.cpp`
- Create: `qt_console/pages/product_model_page.h/.cpp`
- Modify: `qt_console/CMakeLists.txt`

**Interfaces:**
- Consumes: `ApiClient`, `DataTable`, `Card`
- Produces: 串口/网络设备扫描、资源状态、产品型号创建

- [ ] **Step 1: 设备管理**

- 串口设备表：端口、描述、状态；扫描按钮 `GET devices/serials`。
- 网络设备表：IP、主机名、状态；扫描按钮 `GET devices/network`。
- 资源状态：`GET resource-pool/status`，显示 TPU/内存/磁盘。
- 选中网络设备可查看 `GET devices/network/{ip}/info`。

- [ ] **Step 2: 新建产品型号**

- 表单字段参考 `ProductModelCreateView.vue`：产品名称、显示标签、产品线、型号、测试类型、模板等。
- `GET product-models/templates` 填充下拉；`POST product-models` 提交。
- 成功后返回上一页并刷新列表。

- [ ] **Step 3: 验收**

串口/网络扫描有结果；产品型号创建成功出现在 `GET product-models`。

- [ ] **Step 4: Commit**

```bash
git add qt_console/pages/device_page.* qt_console/pages/product_model_page.* qt_console/CMakeLists.txt
git commit -m "feat(qt-console): add device management and product model pages"
```

---

### Task 16: 集成、功能对齐验收、闪烁回归

**Files:**
- Modify: 合并冲突文件
- Create: `qt_console/PARITY_CHECKLIST.md`
- Test: 手动 + curl + 构建

**Interfaces:**
- Consumes: 所有页面
- Produces: 可部署的 `feature/qt-main-parity` 合并结果

- [ ] **Step 1: 合并 workstreams**

按 A → B/D/C/E → F 顺序合并；每合一个：
```bash
git switch feature/qt-main-parity
git merge --no-ff agent/qt-parity-a
cmake --build qt_console/build -j$(nproc)
```
冲突处理原则：共享文件以壳层接口为准，页面文件保留各自实现。

- [ ] **Step 2: 编译 + 静态检查**

```bash
cmake -S qt_console -B qt_console/build -DCMAKE_BUILD_TYPE=Release -DPT_WITH_BMCV=ON \
  -DBMCV_INCLUDE_DIR=... -DBMCV_LIB_DIR=... -DFFMPEG_INCLUDE_DIR=... -DFFMPEG_LIB_DIR=...
cmake --build qt_console/build -j$(nproc)
```
Expected: 0 error；允许已有 MESA/Qt 警告，但不能有新增 warning-as-error。

- [ ] **Step 3: 功能 checklist**

`PARITY_CHECKLIST.md` 逐项打勾：
```markdown
- [ ] 左侧 9 个导航项与 main 一致
- [ ] 产品线切换（Athena2/X2/SM13）
- [ ] 生产测试：新建任务/暂停/恢复/取消/详情/日志
- [ ] 接口测试：扫描/用例勾选/启动/停止/进度
- [ ] 老化测试：集群启动/停止/温度曲线
- [ ] 测试结果：筛选/CSV/详情/日志/AI
- [ ] OEM：SN/MAC 导入/绑定导出
- [ ] SN 抓拍：查询/缩略图/大图
- [ ] IDH：工单/号段/导入/回填
- [ ] 配置管理：Profile CRUD/DTS/测试选项/网络
- [ ] 调机预览：前/后/屏幕/亮度/对比度/最近抓拍
- [ ] 相机预览 5 分钟无闪烁
```

- [ ] **Step 4: 后端契约校验**

对每个页面执行至少一次真实请求，记录 HTTP 状态；不得出现 404/405/500。上传接口用临时文件验证。

- [ ] **Step 5: UI 对照**

在 1920x1080 HDMI 上逐页截图，与 main Vue 页面对照：
- 导航宽 200px、状态栏 36px、内容 20px；
- 卡片/表格/按钮/tag 颜色一致；
- 无重叠、无横向滚动、无空白巨块。

- [ ] **Step 6: Commit 合并结果**

```bash
git add -A
git commit -m "feat(qt-console): align native console with main feature set"
```

---

### Task 17: 部署与交付

**Files:**
- Modify: `qt_console/README.md`, `qt_console/VIDEO_BMCV.md`
- No source changes expected

**Interfaces:**
- Consumes: 构建产物
- Produces: SE9 上可运行的新控制台 + 回滚说明

- [ ] **Step 1: 构建**

```bash
cd /media/cvitek2/martin.xuan/edge_sdk/product_test/product_test
./qt_console/build_aarch64_bmcv.sh
file qt_console/dist-bmcv/product-test-console
```

- [ ] **Step 2: 备份并部署**

```bash
ssh linaro@10.80.40.31 'sudo cp /data/product_test/qt_console/build/product-test-console /data/product_test/qt_console/build/product-test-console.bak-$(date +%Y%m%d-%H%M)'
scp qt_console/dist-bmcv/product-test-console linaro@10.80.40.31:/tmp/product-test-console.new
ssh linaro@10.80.40.31 'sudo systemctl stop product-test-console.service && sudo cp /tmp/product-test-console.new /data/product_test/qt_console/build/product-test-console && sudo chmod 755 /data/product_test/qt_console/build/product-test-console && sudo systemctl start product-test-console.service'
```

- [ ] **Step 3: 服务检查**

```bash
ssh linaro@10.80.40.31 'systemctl is-active product-test-console.service; tail -50 /data/product_test/log/product-test-console.log'
```

- [ ] **Step 4: 回滚说明**

README 增加：
```markdown
回滚：把 product-test-console.bak-* 覆盖回 build/product-test-console，重启服务。
```

- [ ] **Step 5: Commit**

```bash
git add qt_console/README.md qt_console/VIDEO_BMCV.md
git commit -m "docs(qt-console): document main parity build and rollback"
```

---

## Self-Review

- **Spec coverage:** 12 个 main 视图分别由 Task 5/7/8/9/10/11/12/13/14/15 覆盖；壳层/主题/导航由 1/2 覆盖；API 兼容由 3 覆盖；部署由 17 覆盖。
- **Placeholder scan:** 每个任务都有文件、接口、API endpoint、验收命令；无 TBD。
- **类型一致性:** `PageWidget::api()`、`Route`、`Theme::*`、`ApiClient::put/del/postMultipart/download` 在所有任务中一致。
- **已知偏差:** main 的 WebRTC 在 Qt 中改为 MJPEG/快照（Task 14 明确说明）；ECharts 改为 QPainter 图表（Task 8）；这是平台限制，不是功能缺失。

---

## Execution Handoff

推荐执行方式：**Subagent-Driven**。由 `VO_product_test` 按 Workstream A–F 并行派发 subagent，1–4 由 A 先完成再放行其余 workstream；每个 subagent 在独立 worktree 中工作，完成后由集成者合并并执行 Task 16。
