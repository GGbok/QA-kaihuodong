# GM 控制台 · kow

内网运营/测试用的 GM 工具台。左边选环境、区服、模块，右边开标签页发 GM 命令。

- **前端**：`gm-console/index.html`，单文件（HTML + CSS + JS，无构建、无 CDN、无外部字体），约 5800 行。
- **后端**：`gm-console/proxy.py`，纯 Python 标准库（3.8+，不需要 `pip install` 任何东西），默认监听 `127.0.0.1:8899`。
- **为什么必须有代理**：GM 网关是内网地址，且不返回 `Access-Control-Allow-Origin`，浏览器直连一定被 CORS 预检拦死。页面所有请求都走本地代理转发。

---

## 1. 目录结构

```
开活动，热更/
├── README.md                       ← 本文件
├── .workbuddy/memory/2026-11-16.md ← 完整改动/踩坑记录（排查问题先看它）
└── gm-console/
    ├── index.html                  ← 控制台本体（唯一需要改的前端文件）
    ├── proxy.py                    ← 本地代理：静态服务 + GM 转发 + 热更/活动诊断 + 登录门
    ├── export-environments.json    ← Apifox 导出的网关环境原始数据（38 套）
    ├── records.json                ← 「开活动 → actid」台账（代理读写，最多 300 条）
    ├── ui_state.json               ← 界面状态快照（跨 origin 共享；删掉＝回到各自 localStorage）
    ├── proxy.log                   ← 代理运行日志（proxy.py 自己写，逐行 flush；超 2MB 转 proxy.log.1）
    ├── 启动代理.vbs                ← 【唯一入口】没跑就启动；已在跑会问「停止并重启 / 只开页面 / 取消」
    ├── 启动代理.cmd                ← 备用入口（不被杀软误杀），后台起 + 开浏览器（日志同上）
    ├── 启动代理_带窗口.bat         ← 排错用：窗口常开＝代理在跑，报错直接可见
    ├── 停止代理.vbs                ← 结束跑 proxy.py 的 python 进程（WMI 按命令行匹配，netstat 兜底；不动其它 python）
    ├── 安装开机自启.vbs            ← 把 _GMConsoleProxy_autostart.vbs 放进启动文件夹
    ├── 取消开机自启.vbs            ← 移除自启项
    ├── _GMConsoleProxy_autostart.vbs ← 开机静默自启（不弹窗、不开浏览器）
    └── _cdp/                       ← headless Chrome 测试遗留（182MB，可直接删）
```

> `_cdp/` 只是调试用的 Chrome profile + CDP 脚本，不是运行依赖，删掉不影响使用。

---

## 2. 快速开始

### 2.1 Windows（推荐）

1. 双击 `gm-console/启动代理.vbs`。
2. 等 2 秒，浏览器会自动打开 <http://127.0.0.1:8899/>（也可以手动打开这个地址）。
3. 输入**你自己的 logweb 后台账号密码**登录（`http://10.0.0.122:8787` 的账号，由后台真实验证）。仓库里不带任何默认账号。
4. 停止：双击 `停止代理.vbs`。

**改过 `proxy.py` 要换新代码**：还是双击 `启动代理.vbs`，弹窗选「是（停止并重启）」。不用先点停止再点启动——那样容易两次都点成启动，看到「已在运行」还以为没效果。

已有一个实例时双击 `启动代理.vbs` 会弹三选一：

- **是**：停止旧实例并启动新实例（等同重启，登录会话会重置）
- **否**：不重启，只打开控制台页面
- **取消**：什么都不做

排错时改用 `启动代理_带窗口.bat`：窗口不关就说明代理活着，报错直接显示在窗口里。启动失败时 `启动代理.vbs` 会把 `proxy.log` 末尾贴进弹窗。

### 2.2 命令行

```bash
cd gm-console
python proxy.py                       # 默认 127.0.0.1:8899，默认网关 10.0.0.244:10002
python proxy.py --port 8899 --target http://10.0.0.244:10002
```

启动成功后控制台会打印网关地址、登录验证来源、热更后台是否可用。

### 2.3 参数

| 参数 | 说明 | 默认 |
|---|---|---|
| `--port` | 本地监听端口（只绑 127.0.0.1） | `8899` |
| `--target` | 默认 GM 网关，页面可用 `X-GM-Target` 覆盖 | `http://10.0.0.244:10002` |
| `--lw-base` | logweb 后台（持 Jenkins 服务账号） | `http://10.0.0.122:8787` |
| `--lw-user` / `--lw-pass` | 后台服务账号（页面登录后改用用户自己的会话） | 环境变量 `LOGWEB_USER/PASS`，**默认空** |
| `--lw-cookie` | 直接指定后台会话 Cookie | 空 |
| `--login-user` / `--login-pass` | 后台连不上时的本地备用账号，不填＝禁止登录 | 空（**默认禁用离线兜底**） |
| `--session-ttl` | 登录会话有效期（秒） | `43200`（12 小时） |

> 登录会话只存在代理进程内存里：**重启代理 = 所有人重新登录**，这是有意设计。

---

## 3. 架构

```
浏览器 (http://127.0.0.1:8899/)
   │  同源，无 CORS 问题
   ▼
proxy.py
   ├─ 静态文件      index.html（仅同目录，禁缓存）
   ├─ /auth/*       登录门：账号交给 logweb 真实验证
   ├─ /gm           → GM 网关 POST /  {cmd,data,sign,time}，目标由 X-GM-Target 决定
   ├─ /records      开活动台账（跨端口/跨浏览器共享的 records.json）
   ├─ /state        界面状态（跨 origin 共享的 ui_state.json；标签页/环境/选区）
   ├─ /hot/*        → logweb 8787 → Jenkins（传包热更、构建状态）
   └─ /act/*        → logweb 8787（活动实例查询、一键关闭用的 actid 扫描）
```

数据来源两条链：

- **GM 网关直连**：开活动、关活动、调时间、赛季、作弊、自定义命令都走 `/gm`。
- **logweb 后台 8787**：热更传包、活动实例诊断、冲突预检、批量关闭扫描走 `/act/*`、`/hot/*`。后台挂了只影响这几块，开活动主链路照常。

---

## 4. 功能模块

左侧「功能模块」点开即在右侧开标签页，可多开、可关闭，打开状态会记住（`#local` 这类 hash 可直达）。

| 模块 | 内容 | 主要 cmd |
|---|---|---|
| **服务器时间** | 读时间、设置时间、时间偏移（快捷 +5m/+30m/+1h/+5h/+8h/+12h/+1d/+3d/+7d）、扫描并一键关闭全部活动（单服/跨服） | `gmGetServerTimeStr` `gmGetServerTime` `gmSystemTimeUpdateTime` `gmSystemTimeAddseconds` `gmSystemTimeReset` `reqActivityList` `gmCloseActivity` `gmCloseCrossActivity` |
| **本服活动** | pid 多选/手填、按天数开活动、时间窗预览、关闭活动（与跨服卡结构对称） | `gmOpenActivity` `gmCloseActivity` |
| **跨服活动** | 分组 `arrKids`、开活动、可选「先发跨服资格」、关闭、同玩法冲突预检、一键读取并关闭全部跨服实例 | `testCertificate` `gmOpenCrossActivity` `gmCloseCrossActivity` |
| **跨服资格** | 按国力榜前 N 名发资格、指定玩家角色发资格、重载/补发资格、发资格+开跨服一步完成 | `testCertificate` `testCertificateRole` `reTriggerCertificateInit` `testAutoOpenCrossActivity` |
| **赛季** | 调时间（赛季节点，含「往后调 7 天」）、作弊刷活跃、联盟赛季资格计算、开/关赛季（两套 pid）、添加赛季积分（3 个接口）、赛季作弊（卡顶统一 uid；加声望 / 任务进度 / 加运营活动积分） | `gmSystemTimeUpdateTime` `gmSystemTimeAddseconds` `cheat_RefreshAllianceMemberActiveTime` `gmCalculateAllianceSeasonCert` `testOpenSeasonActivity` `cheat_closeActivity` `cheatActivityFunc` |
| **请求日志 / 自定义命令** | 每条请求的时间/命令/目标/耗时/返回，任意 cmd + JSON body 直接发（支持原文透传） | 任意 |
| **传包热更** | 选机器 + 选包上传、构建状态跟到队尾、构建成功后延迟 5 秒自动发 `hotfixFile`（页面发 / 交给 Jenkins 发，二选一）、整段热更文档粘贴自动拆条 | `hotfixFile` `hotfixReloadSproto` `boardServerCmd` 等 |

### 4.1 几条固定规则（改代码时别破坏）

1. **不加没要求的可编辑参数**。卡片一般只有「发送 + body 预览（可折叠）+ 结果」，参数能固定就固定。
2. **kid 相关参数一律取左侧区服选区**（`kids()` 升序；单值接口取第一个）。不在卡片里再放一遍输入框。
3. **`sign` / `time` 是固定对**：`sign = 7bdddaedb4c4c194371cf4dcb48e034b`，`time = 14554558413`。只换其中一个必报 `req vertify sign error`；服务端不校验时间新鲜度，可以长期用。
4. **结果区口径**：成功只显示 `✔ msg`（不铺返回体），失败才显示红字原因 + 返回体 + 排查建议；查询类命令用 `showResult(..., {keep:true})` 才打印返回。

### 4.2 活动分类

pid 前两位决定类型，配置表里写错也会被纠正：

| 前缀 | 分类 | 单/跨服 |
|---|---|---|
| `13` | 单服运营 | 单服 |
| `15` | 跨服运营 | 跨服 |
| `14` | 单服小游戏 | 单服 |
| `17` | 单服节日 | 单服 |
| `19` | 单服节日礼袋 | 单服 |
| `20` | 跨服节日 | 跨服 |
| 其它 | 其它（按 `ACT_CFG` 第 2 列） | 按配置 |

活动表 `ACT_CFG` 共 34 条（19 单服 / 15 跨服），格式：

```js
[活动PID, 是否跨服, 跨服资格cid('' = 取 pid 前 5 位), 名称]
```

多选下拉按分类分组，带搜索、分类筛选条（显示「已选/总数」）、全选可见、清空全部、手动填 pid（逗号/空格/换行/分号都能分隔，回车添加）。手填的 pid 会以胶囊形式单独列出，点 × 移除。

---

## 5. proxy.py 接口

所有 `/gm`、`/hot/*`、`/act/*`、`/records` 都需要登录令牌（`X-GM-Session` 头或 `gm_session` Cookie），未登录返回 `401 {needLogin:true}`。**只有 `/health`、`/auth/*`、`/state` 免登录**（页面在登录前就要先恢复界面状态）。

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/health` | 探活 + 版本。`{service:'gm-console-proxy', v:4, auth:true, hot:true, state:true, defaultTarget}` |
| GET | `/state` | 界面状态快照 `{ok, ts, keys:{localStorage键:值}}`。**免登录**（登录前就要用），不含账号/密码/会话 |
| POST | `/state` | 覆盖写 `{ts, keys}`。`ts` 比现存旧则回 `stale:true` 不覆盖；键名不以 `gm.` 开头、或含 `login`/`sess`/`statsync` 一律丢弃 |
| POST | `/auth/login` | `{username,password}` → `{ok,token,mode}` + `Set-Cookie: gm_session`。`mode=backend`（logweb 验证）；只有显式配了 `--login-user/--login-pass` 才可能出现 `offline` 回落，默认没有 |
| POST | `/auth/logout` | 清令牌 + 清后台会话，下发过期 Cookie |
| GET | `/auth/state` | 当前登录用户、模式、过期时间、后台地址 |
| POST | `/gm` | GM 命令转发。body 原样转发到 `X-GM-Target`（缺省用 `--target`），20 秒超时 |
| GET/POST | `/records` | 开活动台账。POST `{key:'kind\|pid', actid, ...}`；GET 返回全部，超 300 条按时间淘汰 |
| GET | `/hot/servers` | 热更机器列表 + 参数定义 + hints |
| POST | `/hot/upload` | multipart 流式转发到 8787，不落内存（上限 1GB） |
| POST | `/hot/parse` | 热更步骤文本 → 命令列表 |
| GET | `/hot/queue` `/hot/build` | 排队/构建状态 |
| GET | `/act/envs` | logweb 环境列表（id 形如 `<ip尾段>_qa_<环境名>`，如 `244_qa_xxx`） |
| GET | `/act/status?env=&pid=` | 单个玩法当前实例（pid 可省略，改传 `type`/`subType`） |
| GET | `/act/scan?env=&pids=` | 批量扫玩法实例，6 路并发，去重 actid，过滤已结束状态 |

其他行为：

- 所有响应带 `Cache-Control: no-store`，改完 `index.html` 刷新即生效。
- CORS 全放开（`ACAO: *`），允许 `X-GM-Target` / `X-GM-Token` / `X-GM-Session`。
- `probe_running()`：启动前 GET `/health`，认出已有实例就打印提示并 `exit 0`，不会再起第二个。

---

## 6. 已知坑（都是实际踩过的）

### 端口 / 进程

- **活动类 GM 命令只在 outweb 端口生效**（10002 / 10402 / 10802…）。打 default/innerweb 端口（10001/10401/10801）任何 cmd 都回 `{"msg":"req body cmd error","result":false}`。
- **`hotfixFile` 相反，只注册在默认 web 端口**（xx01），打 outweb 会回 `webAPI.handle cmd:hotfixFile error`。页面里「发送到」下拉默认就挑 web 端口，别改错。
- **不要同时跑两个代理**。Windows 的 `SO_REUSEADDR` 允许同端口双 bind，两个进程都在 listen，连接被内核随机分派 → 登录会话分裂 → 页面报 `Failed to fetch`。现在的防护：`proxy.py` 的 `probe_running()` + 启动脚本用 `ServerXMLHTTP` 探活（旧代码用 `MSXML2.XMLHTTP`，会继承系统代理设置，连 `127.0.0.1` 都失败 → 误判没在跑 → 起第二个）。
- **换代码只需一个入口**：双击 `启动代理.vbs`，已在跑时选「是」即停旧起新。旧行为是发现实例直接退出、只留一句「先停止再启动」，用户两次点成启动就误报「重复」。
- **日志由 `proxy.py` 自己写**（`_setup_logging()`：追加 `proxy.log`、逐行 flush、超 2MB 转 `.1`）。原因是原来靠 `cmd /c "... >> proxy.log 2>&1"` 包一层隐藏 cmd 时，进程被连带收走会**一条日志都不留**，根本没法查。现在三个入口都直接拉 `pythonw.exe`（同目录有就用），没有 cmd 中间层、没有控制台窗口。
- **`pythonw.exe` 直接跑 `proxy.py` 会秒退**——`sys.stdout/stderr` 为 `None`，第一条 `print()` 抛 `AttributeError`。已由 `_setup_logging()` 用 `_Tee` 兜住（有控制台→同时打屏；没有→只写文件）。改日志相关代码时别把这个兜底删了。
- 代理用 `cmd &` 起会随命令结束被杀；要常驻就双击脚本或 `run_in_background`。

### 脚本编码

- **VBS 里不要用 `cmd /c ... ^| findstr ...`**。`^|` 是 cmd 的转义管道，在没有外层引号时它会把 `|` 变成普通参数传给前一条命令，管道失效、输出为空。旧版 `停止代理.vbs` 就栽在这上面：明明有进程监听 8899，却永远报「没有找到」。现在的做法是 WMI 按命令行匹配 `proxy.py`，兜底在 VBS 里自己 `Split` netstat 输出。
- 杀进程用 `WshShell.Run("taskkill /PID n /F /T", 0, True)` 并检查返回码；`On Error Resume Next` + `WshShell.Run` 不会因为 taskkill 失败而报错，别拿 `Err.Number` 当成功判据。
- **VBS 必须 GBK 无 BOM**。WSH 按系统 ANSI 代码页读脚本，UTF-8 BOM 会被当成第一个字符 → `800A0408 无效字符 行1字符1`；UTF-8 无 BOM 则中文乱码。
- **BAT/CMD 必须 GBK + CRLF 无 BOM**，不要加 `chcp 65001`（中文 Windows 的 cmd 按 OEM 逐字节读，UTF-8 + LF 会错位成 `cho`/乱码）。
- 等待用 `ping -n 3 127.0.0.1 >nul`，不要用 `timeout /t`——PATH 里若有 Git 的 GNU `timeout` 会抢同名命令。
- 杀软可能隔离 `启动代理.vbs`（实测 0.6 秒内被隔离两次），`.cmd` 一般没事，所以两个入口都留着。

### GM 协议

- 响应结构是 `{msg, result, data}`，不是 `{success, errorCode}`；`result:false` 就是失败。`judgeOk()` 已封装。
- 校验顺序：先 sign，再 cmd。所以 `sign/time` 不对时看到的是 `req vertify sign error`，与命令本身无关。
- **开活动的时间窗不是任意值**：`endTime` 必须落在活动配置的收档允许区间内（区间 = `[收档秒-1, 收档秒+2h]`），否则回 `endTime is not in 21:59:59~23:59:59`。页面会自动从报错里解析区间并纠正重试。
- **日界必须按服务器时区算**。各服 `gmGetServerTime` 返回的是被加速过的游戏时间（2035/2040 都可能），且时区不一定是 +8。`serverNow()` 用「服务器时间串 - unix 秒」反推时区，`calcWindow()` 用 `srvDayStart()` 取服务器当日 0 点。切服（kid 变）会重校时区；窗口已过期会自动顺延到下一个可用窗口（最多 3 次）。
- **同玩法只能有一个实例**：服务端按 `type + subType` 判定，pid 末三位只是序号。同玩法换序号再开必报 `activity xxx conflit`。页面开活动前会先查同玩法实例并弹确认；关闭时也会按同玩法回查 actid。
- 网关返回**没有 `actid` 字段**：不带 `isSub` 的那条实例的 `id` 才是关闭要用的 actid（带 `isSub` 的是子实例，不能用来关父活动）。`pickActid()` 已按这个口径解析。
- `reqActivityList` 很慢（合法 kid 上可能 70 秒不回），内部超时按 20 秒设，别拿它当 actid 查询主路径——主路径是 `records.json` 台账。

### 环境 / 数据

- 内置 38 套网关环境，老 25 套顺序不动、新 13 套追加，避免下拉选项位置跳动。
- localStorage 里的环境覆盖表是**按名增量补齐合并**的：内置表新增环境会自动出现，不用手清缓存。
- 账号密码明文存在 `localStorage['gm.console.login.v1']`（只有勾「记住账号密码」才写）；登录令牌存 `sessionStorage['gm.console.sess.v1']`。

---

## 7. 本地存储键

| key | 内容 |
|---|---|
| `gm.console.cfg.v3` | 当前环境名、线路 |
| `gm.console.envs.v1` | 环境覆盖/新增（增量合并） |
| `gm.console.tabs.v1` | 打开了哪些标签、当前激活 |
| `gm.console.actids.v2` | 开活动 → actid 台账（本地副本，真源在 `records.json`） |
| `gm.console.pidSel.v1` | 三处活动 pid 多选的选择 |
| `gm.console.crossCert.v1` | 跨服「先发资格」勾选态 + cid + 前 N 名 |
| `gm.console.hotAuto.v1` | 热更发送模式（页面发 / 交给 Jenkins 发 / 只传包） |
| `gm.console.machineAddr.v1` | 热更机器 → 手工指定地址 |
| `gm.console.sess.v1` | 登录令牌（sessionStorage） |
| `gm.console.login.v1` | 记住的账号密码（localStorage，明文） |
| `gm.console.statsync.v1` | 状态同步时间戳（不参与同步，只用来比谁新） |

> **跨 origin 共享**：`http://127.0.0.1:8899/` 和「本地文件 / 预览面板」是不同 origin，localStorage 天然各存一份，原来两边标签页、选中环境/活动都对不上。现在除 `sess` / `login` / `statsync` 外，所有 `gm.*` 键都会同步到 `ui_state.json`：页面首屏**在主脚本之前**用同步 XHR 从 `/state` 拉一次（时间戳新的赢），之后任何写入 400ms 防抖回推。代理没开就自动跳过，不影响单机使用。

---

## 8. 开发 / 自测

改完 `index.html` 至少做这两步：

```bash
node --check <(sed -n '/<script>/,/<\/script>/p' index.html | sed '1d;$d')   # 或把 script 段落抽出来检查
```

页面自带 `?selftest=1` 自检；调试时用 headless Chrome + CDP（参考 `_cdp/*.mjs`）：

```bash
chrome --headless --remote-debugging-port=9301 \
  --no-sandbox --disable-dev-shm-usage --user-data-dir=./_cdp/prof
```

测试要点：

- 用 `fetch` 打桩代替真网关，**不要向游戏服发写命令**（开/关活动、改时间、作弊类都算写）。
- 测试产生的假 `records.json` 记录记得按 key 删掉。
- 测完关掉 headless Chrome，只杀 `CommandLine` 含 `--headless` 的残留进程，别误杀用户浏览器。
- 改 `proxy.py` 后必须重启代理再测，旧进程没有新路由。

---

## 9. 安全注意

- 仅限内网使用。`proxy.py` 默认只绑 `127.0.0.1`，不要改成 `0.0.0.0`，也不要把目录挂到公网/内网共享。
- `sign` 与 `time` 是写死的（协议要求成对），源码里能看到；`logweb` 账号默认也在源码里。要收紧就改 `--lw-user/--lw-pass/--login-user/--login-pass` 或环境变量，别指望前端藏住。
- 页面能发任意 GM 命令（自定义命令卡），等于持有网关写权限。账号只发给需要的人。

---

## 10. 变更记录

完整时间线（每个功能为什么这么写、踩了什么坑、怎么验证的）在：

```
.workbuddy/memory/2026-11-16.md
```

排查问题时先看那里，比翻代码快。

<!-- seagull:auto:begin 由 github-auto-push 自动生成，请勿手改本区块 -->

## 项目概览

- 仓库：[GGbok/QA-kaihuodong](https://github.com/GGbok/QA-kaihuodong)
- 文件数：13
- 主要语言：其它 38% / Batch 15% / JSON 15% / HTML 7%
- 最近更新：2026-12-11 10:20

## 目录结构

```
├── gm-console/
│   ├── _GMConsoleProxy_autostart.vbs
│   ├── export-environments.json
│   ├── index.html
│   ├── proxy.py
│   ├── records.json
│   ├── 停止代理.vbs
│   ├── 取消开机自启.vbs
│   ├── 启动代理.cmd
│   ├── 启动代理.vbs
│   ├── 启动代理_带窗口.bat
│   └── 安装开机自启.vbs
├── .gitignore
└── README.md
```

<!-- seagull:auto:end -->
