# 桌面版与 MCP 评论读取对比（2026-12-13）

## 结论

本机实测中，决定评论接口是否要求验证码的主要差异是有效的数盟 DUID 设备身份。
桌面版启动时自动取得并保存游客 DUID，再编码为标准 `X-App-Device`。
MCP 在未导入数盟设备码时只保存随机 UUID，评论接口会返回验证码挑战。

将全新申请的 DUID 编为标准设备码后，MCP 原有版本号、签名实现和账号均可继续使用。
匿名请求也成功。因此这组测试不支持“必须登录”“必须升级版本号”或“验证码换成
SESSID 就能持续使用”的解释。

这说明当前测试环境中的原因，不能保证服务端未来永远不再要求验证。

## 对比基线

- MCP：`yufeng-liang/coolapk-mcp-pro`，上游提交
  `1af9894a8c6549a7abf9cf57c95cf0924a66a882`（0.7.1）。
- 桌面版：`coolapk-desktop/coolapk-desktop` 的 `v1.51.2`，发布目标提交
  `afbc5c022e1774a329c73d9979e4c5cb4c4ee66a`。
- 已下载的主分支 `client.rs` 与上述 tag 的文件内容一致。
- 桌面版账号文件中账号数量为 0，没有 `captchaValidation`；存在持久化游客 DUID。
- 对比使用同一台电脑、同一网络环境、同一组评论接口参数；每次直连 API 对比前清空
  HTTP 客户端 Cookie，不携带手工验证凭证。设备标识和账号凭据不写入本报告。

## 请求链路

| 项目 | 桌面版 v1.51.2 | MCP 上游 0.7.1 | 实测意义 |
| --- | --- | --- | --- |
| 游客身份 | 自动申请并持久化 DUID | 无设备码时生成 UUID | 本次主要差异 |
| 设备码 | DUID 与机型等 9 字段逆序 Base64 | 已支持编码导入，但默认仅生成 UUID | 编码形状正确但 ID 随机仍被要求验证 |
| App 版本 | 16.6.5 / 2610162 | 16.2.0 / 2604201 | 单独更新不能解决 |
| SDK 请求头 | 36 | 35 | 与版本信息一起更新仍不能解决 |
| 签名 bcrypt cost | 4 | 10 | 有效 DUID 下两者均成功读取 |
| 签名基础数据 | 内嵌数据 | 从本机 APK 提取缓存 | 读取到的 930 字节完全相同 |
| 匿名签名 | 游客请求同样签名 | 匿名开关启用后省略签名 | 需要在独立匿名初始化方案中修正 |
| 验证码 | 明确收到挑战才手工验证，然后重试一次 | 上游仅报错、冷却 | 本地修订版已增加人工回调 |
| 验证凭证 | 保存 `NEC`，空字段用 `validate` Cookie | 本地修订版按挑战字段传递 | 只证明过验证后首次请求成功 |

桌面版源码依据：

- [client.rs](https://github.com/coolapk-desktop/coolapk-desktop/blob/v1.51.2/src-tauri/src/coolapk/client.rs)：
  `initialize_device_identity`、`ensure_guest_device_identity`、`guest_device_code`、
  `device_code_with_profile`、`request_api_from_with_validation`、
  `get_feed_replies_with_captcha`、`validation_for_request`。
- [shuzilm.rs](https://github.com/coolapk-desktop/coolapk-desktop/blob/v1.51.2/src-tauri/src/coolapk/shuzilm.rs)：
  新建合成标识、申请 DUID、保存并复用身份。
- [auth.rs](https://github.com/coolapk-desktop/coolapk-desktop/blob/v1.51.2/src-tauri/src/coolapk/auth.rs)：
  Token V3、请求版本与签名版本绑定、cost=4。
- [native_device.rs](https://github.com/coolapk-desktop/coolapk-desktop/blob/v1.51.2/src-tauri/src/coolapk/native_device.rs)：
  桌面平台使用兼容机型，不读取 Windows 硬件作为 Android 机型。

## 控制变量实测

| 请求身份与配置 | 结果 |
| --- | --- |
| MCP UUID，无账号 Cookie，原参数 | 要求验证码 |
| MCP UUID，只将签名 cost 改为 4 | 要求验证码 |
| MCP UUID，使用桌面版版本和请求头 | 要求验证码 |
| 桌面版旧的随机游客设备码，使用桌面版请求头 | 要求验证码 |
| 有效游客 DUID 标准设备码，MCP 原版本及 cost=10 | 成功，19 条（第二页） |
| 有效游客 DUID 标准设备码，桌面版版本及 cost=4 | 成功，19 条（第二页） |
| 随机 ID 编成同样标准格式，桌面版参数 | 要求验证码 |
| 全新申请的 DUID，MCP 原参数，无账号 Cookie，补丁帖首页 | 成功，23 条 |
| 同一个全新 DUID，无账号 Cookie，整包帖首页 | 成功，23 条 |
| 同一个全新 DUID，现有账号 Cookie，整包帖第二页 | 成功，19 条 |

首次申请新 DUID 时环境代理连接失败；不使用环境代理后申请成功。
这是一项已观察到的网络差异，独立初始化命令需要明确处理或配置代理选择。

将全新设备码保存在本机配置后，两个独立 stdio MCP 进程各执行下列四项，全部成功，
没有验证码回调，也不使用此前的验证码凭证文件：

| 操作 | 进程一 | 进程二 |
| --- | --- | --- |
| 补丁帖 75327150 首页 | 23 条 | 23 条 |
| 整包帖 75031748 首页 | 23 条 | 23 条 |
| 整包帖第二页 | 19 条 | 19 条 |
| 一条父评论的楼中楼 | 1 条 | 1 条 |

数量为 API 实际返回的数组长度，不代表全部独立评论数，也不代表已抓完整讨论区。

## 验证码修订的验证边界

人工验证后首次请求返回 20 条评论；但只保存 SESSID 后在新进程重试，仍要求验证码。
因此 `0.8.0` 移除了尚无实测支持的 SESSID 自动换票逻辑，保留与桌面版
一致的 `NEC` 凭证传递方式。凭证失效时仍可能需要人工验证，不能承诺一次验证永久有效。

本地 HTTP 回调、来源校验、账号和设备隔离、错误输出及端点冷却由自动化测试覆盖；
这些测试使用模拟上游响应，不能代替真实服务器的持续复用验证。

## 已完成与待完成

已完成：定位设备身份差异、申请独立 DUID、本机持久化、新进程静默读取验收、验证码
回调与打包支持。

0.8.0 增加独立 `coolapk device-init` 命令，申请并保存 DUID；重复执行复用已有身份。
匿名模式同样发送设备签名，包内附带离线签名数据，无需桌面版或 APK。
初始化默认直连，`--use-env-proxy` 可选择环境代理；正常工具调用不会重复申请身份。
