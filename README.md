# 园区车辆审核自动化

当前脚本支持“危货车辆预约、非危货车辆预约、访客预约”三个选项卡，流程均为“企业管理员 → 待审核 → 审核 → 处理结果选择通过/驳回 → 确定”。

## 0. 傻瓜版：双击图形界面

发布包中的 `车辆审核助手.app` 是 PyInstaller 打包的独立 macOS 应用，可直接双击运行；首次打开时如果 macOS 提示“无法验证开发者”，请右键点击应用，选择“打开”，再确认一次。

独立 App 的登录状态、日志和截图保存在：

```text
~/Library/Application Support/车辆审核助手/
```

首次运行会尝试复用桌面 `vehicle-audit-automation/.browser-profile` 中的登录态；如果没有复用成功，点“登录/检查环境”手动登录一次即可。Windows 发布包会内置 Chromium 和必要的 VC++ 运行库；若内置浏览器不完整，程序会回退到当前用户的 Playwright 缓存并尝试自动安装。

开发目录下仍保留 `启动车辆审核助手.command`，用于源码运行。

### Windows 版本

Windows 版不能在 macOS 上交叉编译。可以在 Windows 10/11 本地构建，也可以直接使用 GitHub Actions 云端构建。

#### 方式一：本地构建

1. 安装 Python 3.10+，安装时勾选 **Add python.exe to PATH**；
2. 解压源码包并进入项目目录；
3. 双击 `build_windows.bat`，脚本会自动创建虚拟环境、安装依赖、下载 Chromium、打包并生成 ZIP；
4. 构建完成后运行 `dist\车辆审核助手\车辆审核助手.exe`；
5. 如需重新压缩，可在 PowerShell 中执行 `.\package_windows.ps1`，生成 `dist\车辆审核助手-Windows.zip`。

#### 方式二：GitHub Actions 自动构建

仓库已包含 `.github/workflows/build-windows.yml`。把项目推送到 GitHub 后：

1. 进入 **Actions** 页面，选择 **Build Windows App**；
2. 点击 **Run workflow** 可手动构建；
3. 推送 `v1.0.0` 这类 tag 时，会自动构建并把 ZIP 发布到 GitHub Releases；
4. 构建产物也会作为 Actions Artifact 保留 30 天，名称为 `车辆审核助手-Windows`。

工作流会把 Chromium、Playwright 驱动、Python 运行时和 VC++ 运行库复制进 `dist\车辆审核助手\_internal`，因此解压 ZIP 后可直接运行，不要求目标电脑预先安装 Python 或 Playwright。

Windows 独立 App 的数据目录为：

```text
%APPDATA%\车辆审核助手\
```

首次运行若出现 SmartScreen 提示，可点击“更多信息”→“仍要运行”。未做 Windows 代码签名时，该提示属于正常现象；若要消除该提示，需要购买并配置 Windows 代码签名证书。

界面操作顺序：

1. 点 **1. 登录/检查环境**，在弹出的浏览器中完成企业级登录和验证码；登录成功后脚本会自动保存状态并关闭浏览器；
2. 在“预约类型”中选择危货车辆、非危货车辆或访客预约；
3. 点 **2. 演练（不提交）**，确认识别到的预约编号、车牌/访客姓名和单位；
4. 点 **3. 试跑 1 条**，确认真实提交结果；
5. 试跑成功后，设置条数和筛选条件，点 **4. 批量提交**；
6. 点 **5. 打开日志文件夹**查看 JSONL 日志、提交前后截图和 `gui-output.log`；
7. 如果任务卡住，点 **停止任务**终止当前自动化进程。

图形界面会自动检查并安装 Python 依赖；真实提交前会弹出二次确认。首次登录必须人工输入账号、密码和图形验证码，这是验证码机制决定的；登录状态保存后，后续无需重复输入。

除“登录/检查环境”外，演练、试跑和批量提交默认使用无头浏览器，不会弹出浏览器窗口。需要观察页面操作时，勾选“显示浏览器窗口（默认无头运行；仅排障时勾选）”即可。

## 1. 首次登录

如果登录状态失效，先运行：

```bash
./.venv/bin/python login_and_inspect.py
```

在弹出的浏览器中选择“企业级”，手动输入账号、密码和图形验证码。登录状态保存在 `.browser-profile/`，不会保存密码。

## 2. 先演练，不提交

```bash
./.venv/bin/python approve_vehicles.py --max 1
```

演练模式只会读取列表并打印预约编号、车牌/访客姓名和单位，不会打开审核详情，也不会提交。

切换预约类型：

```bash
./.venv/bin/python approve_vehicles.py \
  --appointment-type "非危货车辆预约" \
  --max 1
```

可选值为 `危货车辆预约`、`非危货车辆预约`、`访客预约`；默认是危货车辆预约。访客预约没有车牌时，日志和筛选会使用访客姓名、到访单位等字段。

按车牌或企业筛选：

```bash
./.venv/bin/python approve_vehicles.py \
  --plate 新B80243 \
  --company 新疆昌吉宏泰 \
  --max 1
```

## 3. 真实试跑一条

确认演练结果无误后，执行第一条：

```bash
./.venv/bin/python approve_vehicles.py \
  --execute --confirm \
  --max 1 \
  --interval 3
```

脚本默认优先调用系统同一个审核接口，直接提交 `id`、审核结果和处理意见，因此不需要等待详情页、选择器和弹窗动画；如果没有从列表响应中取得审批 ID，会自动回退到浏览器页面点击流程。三类预约分别使用各自的列表和审核接口；访客预约的提交字段为 `checkType/checkReason`，与车辆预约的 `findingAudit/reviewComments` 不同，脚本已自动适配。

页面的“处理意见”为必填项；未指定时，选择“通过”会自动填写“同意”。如需强制使用页面点击流程，可加 `--ui-submit`。如需自定义：

```bash
./.venv/bin/python approve_vehicles.py \
  --execute --confirm \
  --max 1 \
  --opinion "资料齐全，同意入场"
```

## 4. 批量处理

试跑成功后，可调整数量和间隔。接口直提模式下，每条通常只等待审核接口返回；额外间隔默认为 0 秒。如果系统响应较慢或需要人为节流，可设置 `--interval 1`：

```bash
./.venv/bin/python approve_vehicles.py \
  --execute --confirm \
  --max 10 \
  --interval 0
```

只处理指定预约编号：

```bash
./.venv/bin/python approve_vehicles.py \
  --execute --confirm \
  --appointment 577424234 \
  --max 1
```

## 5. 日志和截图

- 审核日志：`approval-logs/approval-时间.jsonl`
- 提交前/后截图：`approval-logs/screenshots/`

每条记录包含预约编号、车牌、企业、状态、消息和截图路径。失败或状态不明确时，脚本不会继续盲目批量处理，需要人工查看截图。

## 6. 注意事项

- 脚本默认是演练模式；真实提交必须同时加 `--execute --confirm`。
- 若页面改版、出现滑块/短信验证、二次确认样式变化，应先停止批量执行并重新采集页面结构。
- 不建议把账号密码写入代码或聊天记录；首次登录由人工完成，后续复用浏览器配置。
- 仅用于本人有权限处理的审核数据。
