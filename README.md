<div align="center">

# MoneyPrinterTurbo 💸

### 一站式 AI 短视频生成工具

只需提供视频<b>主题</b>或<b>关键词</b>，即可自动生成视频脚本、匹配素材、生成字幕和背景音乐，并合成高清短视频。

[![Version](https://img.shields.io/github/v/release/harry0703/MoneyPrinterTurbo?color=blue&label=version)](https://github.com/harry0703/MoneyPrinterTurbo/releases)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](https://github.com/harry0703/MoneyPrinterTurbo/releases/latest)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Downloads](https://img.shields.io/github/downloads/harry0703/MoneyPrinterTurbo/total)](https://github.com/harry0703/MoneyPrinterTurbo/releases/latest)

<a href="https://trendshift.io/repositories/8731" target="_blank"><img src="https://trendshift.io/api/badge/repositories/8731" alt="harry0703%2FMoneyPrinterTurbo | Trendshift" style="width: 250px; height: 55px;" width="250" height="55"/></a>
<a href="https://www.star-history.com/harry0703/moneyprinterturbo"><img src="https://api.star-history.com/badge?repo=harry0703/MoneyPrinterTurbo" alt="Star History Rank" style="height: 55px;" height="55"/></a>

简体中文 | [English](README-en.md) | [日本語](README-ja.md) | [版本发布](https://github.com/harry0703/MoneyPrinterTurbo/releases) | [问题反馈](https://github.com/harry0703/MoneyPrinterTurbo/issues)

</div>

## 界面预览 🖥️

<h4 align="center">WebUI</h4>

![](docs/webui.jpg)

<h4 align="center">API</h4>

![](docs/api.jpg)

---

## 特别感谢 ❤️

<div align="center">
  <a href="https://platform.kimi.com?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&amp;aff=moneyprinterturbo&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_banner" target="_blank"><img src="docs/sponsors/kimi-k3.1-pro-banner-zh.webp" alt="Kimi 赞助 MoneyPrinterTurbo" width="100%"></a>
</div>

感谢 [Kimi](https://platform.kimi.com?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&aff=moneyprinterturbo&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_platform) 赞助本项目！[Kimi K3.1 Pro](https://www.kimi.com/blog/kimi-k3?aff=moneyprinterturbo&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_blog) 是 Moonshot AI 迄今能力最强的 3T 级开放权重模型，拥有原生视觉能力与 100 万 Token 上下文，在知识工作、推理和长周期任务中展现前沿性能。在 MoneyPrinterTurbo 中，K3.1 Pro 能直接驱动视频创作，不仅撰写视频文案，还会提炼素材搜索关键词、决定成片画面；对内容理解越准确，匹配到的素材就越贴题。

**MoneyPrinterTurbo 用户专属优惠：新用户通过专属链接注册，首次成功充值可获充值金额 10% 的 API 额度。活动截至 2026 年 12 月 31 日。前往 Kimi 开放平台（[中文站](https://platform.kimi.com?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&aff=moneyprinterturbo&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_platform)｜[Global](https://platform.kimi.ai?track_id=track-9e3b711aa2594e378f6fe5b8de718a76&aff=moneyprinterturbo&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_platform)）体验 API。**
<br>

<table align="center">
  <tr>
    <td align="center" width="120">
      <a href="https://www.volcengine.com/activity/ai618?utm_campaign=hw&utm_content=hw&utm_medium=devrel_tool_web&utm_source=OWO&utm_term=MoneyPrinterTurbo"><img src="docs/sponsors/volcengine-logo.svg" alt="火山引擎" height="32"></a><br>
      <a href="https://www.volcengine.com/activity/ai618?utm_campaign=hw&utm_content=hw&utm_medium=devrel_tool_web&utm_source=OWO&utm_term=MoneyPrinterTurbo"><strong>火山引擎</strong></a>
    </td>
    <td align="left">
      感谢字节火山引擎赞助本项目！火山方舟 Agent/Coding Plan 国模套餐<strong>首购 9.9</strong>，支持 GLM-5.3、Kimi-K3、DeepSeek、MiniMax、Doubao 等，注册免费领 <strong>2500w Token</strong>，统一 API，适配编码与智能体开发。<a href="https://www.volcengine.com/activity/ai618?utm_campaign=hw&utm_content=hw&utm_medium=devrel_tool_web&utm_source=OWO&utm_term=MoneyPrinterTurbo">立即前往</a>
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://go.apimart.ai/gh-moneyprinterturbo?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/apimart-logo.png" alt="APIMart" width="100"></a>
    </td>
    <td align="left">
      感谢 <a href="https://go.apimart.ai/gh-moneyprinterturbo?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">APIMart</a> 赞助了本项目！APIMart 是专注 AI 图片/视频生成的低价 API 平台，<strong>GPT-Image-2 低至 &#36;0.006/张，1 美元可出图 160+ 张</strong>。<strong>图片、视频一套异步 API 通吃，换模型不改代码</strong>；提交任务拿 ID，通过轮询或回调获取结果，支持万张级批量生成。按量付费、无月费，通过<a href="https://go.apimart.ai/gh-moneyprinterturbo?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_cta">此注册链接</a>注册即可开用。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://metaso.cn/minimax-h3/?s=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/metaso-logo.png" alt="秘塔科技" width="100"></a><br>
      <a href="https://metaso.cn/minimax-h3/?s=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand"><strong>秘塔科技</strong></a>
    </td>
    <td align="left">
      <strong>视频生成 API｜秘塔科技</strong><br>
      <strong>【MiniMax H3】视频生成 1 分钱一秒</strong>，我们准备了 8,000 张 GPU 支撑服务：<br>
      <strong>768P 低至 0.01 元/秒，1080P 低至 0.016 元/秒。</strong><br>
      支持直出 30 秒视频，API 兼容 OpenAI 协议，支持 ComfyUI，比本地部署还便宜。<br>
      <strong>【HappyWan】限时折扣：5.8 折！</strong><br>
      🎁 通过 <a href="https://metaso.cn/minimax-h3/?s=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_cta">MoneyPrinterTurbo 专属链接注册</a>，即可领取赠送额度及专属优惠。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://modelgo.ai/?utm_source=moneyprinterturbo&amp;utm_medium=sponsorship&amp;utm_content=readme&amp;campaign_id=moneyprinterturbo&amp;ad_group_id=readme&amp;utm_campaign=moneyprinterturbo"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/sponsors/modelgo-logo-dark.svg"><img src="docs/sponsors/modelgo-logo-light.svg" alt="ModelGo" width="120"></picture></a>
    </td>
    <td align="left">
      感谢 <a href="https://modelgo.ai/?utm_source=moneyprinterturbo&amp;utm_medium=sponsorship&amp;utm_content=readme&amp;campaign_id=moneyprinterturbo&amp;ad_group_id=readme&amp;utm_campaign=moneyprinterturbo">ModelGo</a> 赞助本项目！写脚本、做封面、生成视频素材，<strong>一个 API Key 调用多款 AI 模型</strong>。<br>
      🎬 <strong>生成原创视频画面。</strong>支持 Seedance 2.5、Seedance 2.0 Mini、MiniMax H3、Veo 3.1、HeyGen、MAGI 等主流视频生成模型，可根据创作需要生成短视频素材。<br>
      ✍️ <strong>脚本和封面一起准备。</strong>用 DeepSeek、Kimi、Gemini、GPT 撰写视频文案，用 GPT、NanoBanana、Seedream 生成封面配图。<br>
      💰 <strong>批量创作，成本看得见。</strong>Seedance 2.0 Mini 限时 <strong>3.2 折</strong>，720P 视频素材约 <strong>0.16 元/秒</strong>，5 秒约 <strong>0.80 元</strong>。<br>
      🎁 <strong>新用户充值最高赠 25 美金</strong> 👉 <a href="https://modelgo.ai/?utm_source=moneyprinterturbo&amp;utm_medium=sponsorship&amp;utm_content=readme&amp;campaign_id=moneyprinterturbo&amp;ad_group_id=readme&amp;utm_campaign=moneyprinterturbo">查看模型价格，立即使用</a>
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://modelflare.dev/?utm_source=github&amp;utm_campaign=moneyprinterturbo&amp;utm_medium=sponsorship&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/modelflare-logo.png" alt="Modelflare" width="120"></a>
    </td>
    <td align="left">
      感谢 <a href="https://modelflare.dev/?utm_source=github&amp;utm_campaign=moneyprinterturbo&amp;utm_medium=sponsorship&amp;utm_content=readme_zh_thanks">Modelflare</a> 赞助本项目！Modelflare 由美国 Havenbyte LLC 运营，提供稳定、低成本的 AI API 服务，支持 GPT、Claude、Gemini、Grok 等主流模型及常用兼容协议，并提供 40 多种图像与视频模型，支持中国大陆商务合作。<br>
      <strong>缓存命中保障</strong>：指定的 OpenAI 价格优先、稳定和高级分组，每日缓存命中率保障分别为 <strong>65%、75% 和 85%</strong>。符合条件的请求若未达到目标，平台会补偿差额，结算后可在用量看板查看。<br>
      <strong>充值优惠</strong>：单笔充值满 <strong>20 美元</strong>可解锁 GPT 特惠分组（计费倍率 0.015），单笔充值满 <strong>50 美元</strong>可解锁 Claude 特惠分组（计费倍率 0.03）。<a href="https://modelflare.dev/sign-up?utm_source=github&amp;utm_campaign=moneyprinterturbo&amp;utm_medium=sponsorship&amp;utm_content=readme_zh_cta">通过专属链接注册</a>即可参与。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://ofox.ai/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_content=moneyprinterturbo&amp;utm_campaign=moneyprinterturbo"><img src="docs/sponsors/ofox-logo.svg" alt="OfoxAI" width="120"></a>
    </td>
    <td align="left">
      感谢 <a href="https://ofox.ai/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_content=moneyprinterturbo&amp;utm_campaign=moneyprinterturbo">OfoxAI</a> 赞助本项目！MoneyPrinterTurbo 已集成 Ofox 多模型文生视频，配置 API Key 即可使用。Seedance、MiniMax H3、Wan 生成视频素材，GPT Image 2.5、Seedream 制作封面配图，GPT、Claude、Gemini、DeepSeek 打磨脚本、辅助开发。<strong>一个 Key，文本、图像、视频共用余额</strong>；提供 OpenAI 兼容接口及 Anthropic、Gemini 原生接口。<strong>按量付费、价格公开、官方渠道接入，稳定高速不限量</strong>，前往 <a href="https://ofox.ai/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_content=moneyprinterturbo&amp;utm_campaign=moneyprinterturbo">OfoxAI 查看模型与价格</a>。<br>
      用 GPT 写视频脚本？12 月 31 日前，<a href="https://ofox.ai/promo/gpt-api-december-2026?model=openai%2Fgpt-6.2-sol&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_content=moneyprinterturbo&amp;utm_campaign=moneyprinterturbo">查看 GPT-6.2 Sol 的适用优惠价</a>。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://www.shengsuanyun.com/?from=CH_XUQ4OTSK&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/shengsuanyun-logo.jpg" alt="胜算云" height="56"></a><br>
      <a href="https://www.shengsuanyun.com/?from=CH_XUQ4OTSK&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand"><strong>胜算云</strong></a>
    </td>
    <td align="left">
      感谢<a href="https://www.shengsuanyun.com/?from=CH_XUQ4OTSK&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">胜算云</a>对本项目的赞助！胜算云是面向 AI 原生团队的模型 API 聚合平台，汇集 Claude、ChatGPT、Gemini 等海内外大语言模型及多媒体模型，支持统一接入与按量调用。<br>
      平台坚持合规 API 服务，杜绝逆向工程和资源稀释。此外平台提供企业级定制网关，包括团队成本与权限管理、智能路由、安全防护及 BYOK 密钥托管，并提供发票服务。<br>
      🎁新用户通过<a href="https://www.shengsuanyun.com/?from=CH_XUQ4OTSK&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_cta">此链接</a>注册，即可领取 10 元 Token 体验额度。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://www.ucloud.cn/site/active/astraflow?ytag=geo_waituo_Money&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/astraflow-logo.png" alt="星图 AstraFlow" height="56"></a><br>
      <a href="https://www.ucloud.cn/site/active/astraflow?ytag=geo_waituo_Money&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand"><strong>星图 AstraFlow</strong></a>
    </td>
    <td align="left">
      感谢 <a href="https://www.ucloud.cn/site/active/astraflow?ytag=geo_waituo_Money&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">星图 AstraFlow</a> 赞助本项目！<a href="https://f.howxm.com/xs/u/HVFW5X8EIYV1?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_cta">点击领取 50 元算力金</a><br>
      🎬 <strong>视频模型一站式调用</strong>：聚合 MiniMax-H3，Seedance-2.5 等主流视频生成模型，文案生成 + 视频生成一个平台全搞定，无需多端注册、多处对接<br>
      🚀 <strong>200+ 大模型一键调用，新模型当日上架</strong>：聚合 DeepSeek V4.1、Kimi K3、Qwen 3.8 Max、GLM 5.3 等 200+ 主流大模型，新模型上线当天即可接入<br>
      ✅  <strong>企业接入</strong>：完成企业认证后，如有前沿模型的需求接入需求，可联系平台咨询具体事项<br>
      💰 <strong>UCloud 上市公司出品，调用计费透明可控</strong>：按 Key 级别计费，调用明细全程可查<br>
      🎁 <strong>MoneyPrinterTurbo 用户专属福利</strong>：通过<a href="https://www.ucloud.cn/site/active/astraflow?ytag=geo_waituo_Money&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_cta">专属推广链接</a>注册，即享新用户赠送额度，开箱即用！
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://www.runninghub.ai/call-api/llm/models?source=github&amp;inviteCode=n26ynmv0&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/runninghub-logo.png" alt="RunningHub" width="56"></a><br>
      <a href="https://www.runninghub.ai/call-api/llm/models?source=github&amp;inviteCode=n26ynmv0&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand">RunningHub API</a>
    </td>
    <td align="left">
      感谢 <a href="https://www.runninghub.ai/call-api/llm/models?source=github&amp;inviteCode=n26ynmv0&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">RunningHub API</a> 赞助！<a href="https://www.runninghub.ai/call-api/llm/models?source=github&amp;inviteCode=n26ynmv0&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_cta"><strong>免费测试 API</strong></a>【咨询折扣请联系 <a href="mailto:zhenyuedong@haima.me">zhenyuedong@haima.me</a>】<br>
      🎬 <strong>Seedance 2.6 Flash</strong> 在线生成 720p 视频低至 <strong>0.05&nbsp;元/秒</strong>。<br>
      🎁 <strong>指定会员优惠</strong>｜Seedance 2.6 720p <strong>0.15&nbsp;元/秒</strong>起，HappyWan <strong>0.09&nbsp;元/秒</strong>起，Kling 4.5 <strong>0.12&nbsp;元/秒</strong>起，PixVerse V7 <strong>0.14&nbsp;元/秒</strong>起。限时加赠指定模型免费生成次数和积分。<br>
      一个接口调用 <strong>400+ 主流模型、8,000+ 版本</strong>，支持高并发。可接入大模型、多模态和工作流 API，也可用无限画布、ComfyUI 和 Agent 在线制作视频。<br>
      服务数千家企业，<strong>月活用户达 700 万</strong>。随用随充，按需弹性付费。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://www.jalapeno-cloud.ai/MoneyPrinterTurbo"><img src="docs/sponsors/jalapeno-logo.png" alt="Jalapeno Cloud" width="56"></a><br>
      <a href="https://www.jalapeno-cloud.ai/MoneyPrinterTurbo"><strong>Jalapeno Cloud</strong></a>
    </td>
    <td align="left">
      🎄 <strong>圣诞特别福利｜感谢 <a href="https://www.jalapeno-cloud.ai/MoneyPrinterTurbo">Jalapeno Cloud</a> 赞助本项目！</strong><br>
      MoneyPrinterTurbo 已集成 Jalapeno Cloud 多模型 AI 能力，配置 API Key 即可使用。<br>
      🎬 <strong>视频生成：</strong> Seedance 2.5、HappyWand、MiniMax H3<br>
      🖼️ <strong>图像生成：</strong> Nano-Banana-3-Pro、GPT-Image-2.6<br>
      ✍️ <strong>脚本创作：</strong> GPT、Claude、Gemini、DeepSeek<br>
      <strong>一个 Key，文本、图像、视频共用余额！</strong> 提供 OpenAI 兼容接口及 Anthropic、Gemini 原生接口，按量付费、价格透明、官方渠道接入。<br>
      🎁 <strong>圣诞渠道专属折扣：</strong><br>
      MiniMax H3 <strong>5.8 折</strong> ｜ HappyWan <strong>8.5 折</strong> ｜ DeepSeek-V4.1-Flash-1214 <strong>7 折</strong><br>
      🎄 <a href="https://www.jalapeno-cloud.ai/models">查看模型与价格</a> ｜ <a href="https://www.jalapeno-cloud.ai/MoneyPrinterTurbo">领取圣诞福利</a> ｜ 祝大家圣诞快乐，创作不停！
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://link.bach.art/4iW1qZL?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/sponsors/video-rebirth-logo-dark.svg"><img src="docs/sponsors/video-rebirth-logo-light.svg" alt="Video Rebirth" height="56"></picture></a><br>
      <a href="https://link.bach.art/4iW1qZL?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand"><strong>Video Rebirth</strong></a>
    </td>
    <td align="left">
      感谢 <a href="https://link.bach.art/4iW1qZL?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">Video Rebirth</a> 赞助本项目！Video Rebirth 打造面向生产的工业级视频模型 <strong>BACH</strong>。<strong>BACH1.0 Pro 于 2026 年 10 月位列 Artificial Analysis 图生视频排行榜第 2 名</strong>。<br>
      同时开源 HyperFlow 系列，<strong>HyperFlow H3 Flash 发布六天内下载量突破 50 万次</strong>。视频生成价格低至 <strong>&#36;0.03/秒起</strong>。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://www.aigei.com/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/aigei-logo.png" alt="爱给网" width="112"></a><br>
      <a href="https://www.aigei.com/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand"><strong>爱给网</strong></a>
    </td>
    <td align="left">
      感谢<a href="https://www.aigei.com/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">爱给网</a>对本项目的支持与赞助！爱给网是<strong>一站式数字创意素材平台</strong>，汇集音效、配乐、视频、图片、3D 模型及游戏素材，覆盖短视频制作、影视后期、游戏开发和设计创作。从视频画面、背景配乐到场景音效，为创作提供丰富选择。<br>
      爱给开放平台支持 <strong>REST API 与 MCP 接入</strong>，提供音效、配乐、视频和图片的搜索、筛选及文件获取能力，方便接入自动化视频制作、程序化剪辑和 AI 创作工作流，减少手动查找与整理素材的步骤。<br>
      🎁 <strong>搜索与详情查询免费</strong>，支持游客及登录用户下载，并提供<strong>免费下载额度</strong>。具体额度、费用及素材授权范围以平台说明为准。<br>
      👉 <a href="https://www.aigei.com/open?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_open_platform">立即体验爱给开放平台</a> · <a href="https://www.aigei.com/?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_asset_library">浏览爱给素材库</a>
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://hiapi.ai/invite/mpt?utm_source=github&amp;utm_medium=sponsor&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh"><img src="docs/sponsors/hiapi-logo.svg" alt="HiAPI" width="120"></a>
    </td>
    <td align="left">
      感谢 <a href="https://hiapi.ai/invite/mpt?utm_source=github&amp;utm_medium=sponsor&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh">HiAPI</a> 赞助本项目！想给视频加上 AI 生成的画面？HiAPI 汇集 <strong>Seedance、Kling、Veo、Grok Imagine、Wan、海螺、Vidu</strong> 等主流视频模型，支持文生视频和图生视频。<strong>按秒计费，Grok Imagine 720p 低至 &#36;0.0214/秒</strong>。写脚本的文本模型、做封面的图片模型也能用同一个 API 密钥调用。<br>
      <strong>任务失败退还预扣额度</strong>，按量付费，没有月费。<br>
      🎁 通过 <a href="https://hiapi.ai/invite/mpt?utm_source=github&amp;utm_medium=sponsor&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh">MoneyPrinterTurbo 专属链接</a>注册，新用户赠 200 积分，<strong>首充最高加赠 12%</strong>（封顶 &#36;12）。👉 <a href="https://hiapi.ai/invite/mpt?utm_source=github&amp;utm_medium=sponsor&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh">查看视频模型价格</a>
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://88api.net/sign-up?aff=M69i"><img src="docs/sponsors/88api-logo-wide.png" alt="88API" width="120"></a>
    </td>
    <td align="left">
      感谢 <a href="https://88api.net/sign-up?aff=M69i">88API Token聚合平台</a> 赞助本项目！88API 是由香港企业运营的一站式多模型 API 平台。开发者、创作者和 AI 应用用户可通过<strong>统一接口接入文本、图片、语音和视频模型</strong>，覆盖 AI 编程、智能翻译、内容创作、配音、图像生成和视频生成等常见工作流。<br>
      用户可在平台上自由添加和切换服务商（Provider）。<br>
      88API 支持主流国际支付方式，<strong>可开具发票</strong>，并提供<strong>稳定的企业级服务</strong>。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://a6api.ai/?auth=register&amp;aff=EgM2"><img src="docs/sponsors/a6api-logo.webp" alt="A6API"></a>
    </td>
    <td align="left">
      感谢 <a href="https://a6api.ai/?auth=register&amp;aff=EgM2">A6API｜AI Token 交易平台 · Token 界的「拼多多」</a> 赞助本项目！<br>
      🎁 <strong>每天免费用 1000 万 Token</strong>，额度每日自动刷新。每邀请 1 位好友注册，再送 <strong>1000 万 Token</strong>，邀请奖励永不过期！<br>
      🛒 <strong>万家竞价，一站比价</strong>。GPT 倍率低至 <strong>0.01</strong>。一个 API Key 调用全网模型，智能路由自动挑选又快又省的渠道。<br>
      🛡️ <strong>保真渠道，假一赔十</strong>。严查模型掺水、假冒模型和 Token 用量虚报，低价也有品质保障。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://hotapi.ai/en?ref=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh"><img src="docs/sponsors/hotapi-sponsor-badge.png" alt="HotAPI" width="120"></a>
    </td>
    <td align="left">
      感谢 <a href="https://hotapi.ai/en?ref=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh">HotAPI</a> 赞助本项目！面向出海创作者的<strong>低风控限制 / Uncensored（Spicy）多模态 AI API</strong>：一个 API Key 统一调用 <strong>Seedance 2.6、Wan 3.0 / 2.7、HappyWan、MiniMax H3（低至 &#36;0.02/秒）、Seedream 5.5（低至 &#36;0.035/张）</strong> 及 OpenAI 兼容文本模型，创意视频与短剧素材更少误杀黑屏。免国内实名，支持全球 USDT 与银行卡按量直充（&#36;10 起无月租），<strong>失败任务 100% 自动退款</strong>。<br>
      🎁 通过 <a href="https://hotapi.ai/en?ref=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh">MoneyPrinterTurbo 专属链接</a> 注册，<strong>首充满 &#36;20 自动加赠 +&#36;3 额度</strong> 👉 <a href="https://hotapi.ai/en/pricing?ref=MPT&amp;utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh">查看模型与价格</a>
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://reccloud.cn?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/reccloud-logo.svg" alt="录咖" height="36"></a><br>
      <a href="https://reccloud.cn?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand">录咖 AI</a>
    </td>
    <td align="left">
      感谢 <a href="https://reccloud.cn?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">录咖（AI 智能多媒体服务平台）</a> 基于本项目提供免费的 <strong>AI 视频生成器</strong>，无需部署，在线即可使用，对新手更加友好。
    </td>
  </tr>
  <tr>
    <td align="center" width="120">
      <a href="https://picwish.cn?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_logo"><img src="docs/sponsors/picwish-logo.svg" alt="佐糖" height="36"></a><br>
      <a href="https://picwish.cn?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_brand">佐糖</a>
    </td>
    <td align="left">
      感谢 <a href="https://picwish.cn?utm_source=github&amp;utm_medium=sponsorship&amp;utm_campaign=moneyprinterturbo&amp;utm_content=readme_zh_thanks">佐糖</a> 对本项目的支持与赞助！佐糖提供丰富的<strong>在线图像处理工具</strong>，操作简单，帮助用户轻松完成各类图片处理。
    </td>
  </tr>
</table>

## 作者的另一个开源项目：MangoDisk ⭐

<p align="left">
  <strong>面向 macOS、Windows 和 Linux 的开源磁盘清理、空间分析与系统优化工具</strong><br>
  一站式清理缓存、大文件、重复文件和应用残留，并提供磁盘空间分析、应用卸载、启动项管理、系统优化与维护
</p>

<p align="left">
  <a href="https://mangodisk.app/zh">访问 MangoDisk 官网</a> · <a href="https://github.com/harry0703/MangoDisk">查看 GitHub 开源项目</a>
</p>

<p align="center">
  <a href="https://github.com/harry0703/MangoDisk">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://assets.mangodisk.app/images/screenshots/zh/dark-01-deep-cleanup.jpg?ver=3.0.0">
      <source media="(prefers-color-scheme: light)" srcset="https://assets.mangodisk.app/images/screenshots/zh/light-01-deep-cleanup.jpg?ver=3.0.0">
      <img src="https://assets.mangodisk.app/images/screenshots/zh/light-01-deep-cleanup.jpg?ver=3.0.0" width="900" alt="MangoDisk 深度清理界面">
    </picture>
  </a>
</p>

---

## 功能特性 🎯

### 创作入口与工作流

- [x] 提供 **AI Agent、WebUI、API 和 CLI** 四种使用方式，既能快速上手，也能接入自动化流程
- [x] 从主题自动完成脚本、配音、素材、字幕、配乐和剪辑，也支持在每个环节使用自定义内容
- [x] 支持 **批量生成多条成片**、任务历史记录，以及生成设置与 API Key 的导入、导出和恢复
- [x] 显示脚本、配音、素材下载、片段处理和最终渲染等阶段的任务进度

### 脚本与模型服务

- [x] 支持 AI 自动生成或改写 **多语言视频脚本**，也可以直接使用自定义脚本
- [x] 支持 [Kimi / Moonshot AI](https://platform.kimi.com?track_id=track-6eec1e56a4494e52adcaebbcbbefce59&aff=moneyprinterturbo&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features)、[OpenAI](https://platform.openai.com/api-keys)、[Anthropic Claude](https://platform.claude.com/settings/keys)、[Google Gemini](https://aistudio.google.com/app/apikey)、[DeepSeek](https://platform.deepseek.com/api_keys)、[阿里云通义千问](https://dashscope.console.aliyun.com/apiKey)、[Microsoft Azure OpenAI](https://portal.azure.com/#view/Microsoft_Azure_ProjectOxford/CognitiveServicesHub/~/OpenAI)、[火山引擎方舟](https://www.volcengine.com/activity/ai618?utm_campaign=hw&utm_content=hw&utm_medium=devrel_tool_web&utm_source=OWO&utm_term=MoneyPrinterTurbo)、[xAI Grok](https://console.x.ai/)、[MiniMax](https://platform.minimaxi.com/)、[Muse Spark](https://dev.meta.ai/docs/authentication) 和 [小米 MiMo](https://platform.xiaomimimo.com/docs/zh-CN/quick-start/first-api-call) 等主流模型服务
- [x] 兼容 [APIXO AI](https://apixo.ai/dashboard/api-keys)、[APINEBULA](https://apinebula.ai/)、[Jalapeno Cloud](https://www.jalapeno-cloud.ai/MoneyPrinterTurbo)、[88API](https://88api.net/sign-up?aff=M69i)、[HiAPI](https://hiapi.ai/invite/mpt?utm_source=github&utm_medium=sponsor&utm_campaign=moneyprinterturbo&utm_content=readme_zh)、[HotAPI](https://hotapi.ai/en?ref=MPT&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh)、[Modelflare](https://modelflare.dev/sign-up?utm_source=github&utm_campaign=moneyprinterturbo&utm_medium=sponsorship&utm_content=readme_zh_features)、[ModelGo](https://modelgo.ai/?utm_source=moneyprinterturbo&utm_medium=sponsorship&utm_content=readme&campaign_id=moneyprinterturbo&ad_group_id=readme&utm_campaign=moneyprinterturbo)、无限星河 AI（Infistar）、[Fluxion AI](https://fluxionai.space/register?source=github&campaign=moneyprinterturbo&promo=MONEYPRINTERTURBO)、[Cheaper Inference](https://cheaperinference.com/signup)、[Requesty](https://app.requesty.ai/api-keys)、[FutureInfra](https://futureinfra.ai/console/?screen=ai-router)、[Opper](https://platform.opper.ai)、[onomeo](https://onomeo.com/dashboard)、[EmpirioLabs AI](https://platform.empiriolabs.ai/dashboard/api-keys)、[Runcrate](https://www.runcrate.ai/dashboard/api-keys?utm_source=MoneyPrinterTurbo&utm_medium=directory&utm_campaign=gpu_pricing)、[CloudGPU](https://cloudgpu.app)、[cheapaimodel](https://console.cheapaimodel.ai/keys)、[胜算云](https://www.shengsuanyun.com/?from=CH_XUQ4OTSK&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features)、[APIMart](https://go.apimart.ai/gh-moneyprinterturbo?utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features)、[Cloudflare AI Gateway](https://dash.cloudflare.com/)、[魔搭 ModelScope](https://modelscope.cn/docs/model-service/API-Inference/intro)、[AIHubMix](https://aihubmix.com/)、[AIML API](https://aimlapi.com/app/keys)、[EvoLink](https://evolink.ai/dashboard/keys)、[OpenRouter](https://openrouter.ai/settings/keys)、[API Route](https://www.api-route.com/)、[Kimi Code](https://www.kimi.com/code?aff=moneyprinterturbo&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features)、[OpenAI - Codex](docs/codex-provider.md)、[ChatGPT Native OAuth](docs/chatgpt-provider.md)、[Ollama](https://ollama.com/)、[Claude Code 订阅](https://code.claude.com/docs)、[OneAPI](https://github.com/songquanpeng/one-api)、[LiteLLM](https://docs.litellm.ai/docs/providers)、[Groq](https://console.groq.com/keys)、[星渡（Xindu）](https://xindu.xyz) 和 [Pollinations AI](https://enter.pollinations.ai/) 等统一网关、聚合平台和本地运行环境

### 视频与图片素材

- [x] 支持上传自己的 **本地图片和视频**，或从 [Pexels（免费）](https://www.pexels.com/api/)、[Pixabay（免费）](https://pixabay.com/api/docs/) 和 [Coverr](https://coverr.co/developers?ctx=header_navigation) 获取高清库存素材。
- [x] 支持从 [爱给网开放平台](https://www.aigei.com/open?utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_open_platform) 搜索和下载视频素材。下载前需要配置 API Key 并确认费用。
- [x] 支持通过 [秘塔 MiniMax H3](https://metaso.cn/minimax-h3/?s=MPT&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features) 从文本生成 4～15 秒的视频素材，分辨率为 `768P` 或 `2K`，画幅为 `9:16`、`16:9` 或 `1:1`。
- [x] 支持通过 [胜算云 LoomLoom AI 视频](https://www.shengsuanyun.com/?from=CH_XUQ4OTSK&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features) 获取报价并确认费用后生成多段视频素材，再通过项目的配音、字幕和剪辑流程合成成片。
- [x] 支持通过无限星河 AI（Infistar）和 [Jalapeno Cloud](https://www.jalapeno-cloud.ai/MoneyPrinterTurbo) 生成 AI 视频素材。
- [x] 支持原生接入 [火山引擎方舟 Seedance](https://console.volcengine.com/ark/region:ark+cn-beijing/apikey?utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features)，根据脚本片段生成连贯的视频画面。
- [x] 支持通过 [WaveSpeed AI](https://wavespeed.ai) 根据脚本关键词生成原创视频素材。
- [x] 支持通过 [OFox](https://ofox.ai?utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh_features) 调用 Seedance、Wan 等文生视频模型，一个 API Key 即可使用。
- [x] 支持通过 [Modelflare](https://modelflare.dev/sign-up?utm_source=github&utm_campaign=moneyprinterturbo&utm_medium=sponsorship&utm_content=readme_zh_features) 的 Seedance、Wan、Kling、MiniMax H3 或 HappyHorse 模型生成视频素材。
- [x] 支持通过 [HiAPI AI 视频](https://hiapi.ai/en/models?type=video&utm_source=github&utm_medium=sponsor&utm_campaign=moneyprinterturbo&utm_content=readme_zh) 根据提示词生成每段 4 秒的素材。默认模型为 Seedance 2.0 Mini，其他模型包括 Seedance 2.0 Fast、Seedance 2.0、Seedance 2.5 和 LTX 2.5 Fast。
- [x] 支持通过 [HotAPI AI 视频](https://hotapi.ai/en?ref=MPT&utm_source=github&utm_medium=sponsorship&utm_campaign=moneyprinterturbo&utm_content=readme_zh) 根据提示词生成视频素材。默认使用 MiniMax H3 生成 5 秒片段，也可选择 Seedance 2.0 Mini、Seedance 2.6 Flash、Seedance 2.6、Wan 3.0、HappyWan 或 Berry 1.0 生成 4 秒片段。
- [x] 支持通过 [MuAPI](https://muapi.ai) 的异步文生视频接口生成 3～12 秒的素材，可配置 Endpoint、画幅、分辨率和轮询参数。
- [x] 支持通过 [useapi.net](https://useapi.net/docs/api-google-flow-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration) 连接自己的账号生成视频和图片。使用 Google AI 订阅，通过 Google Flow 或 [Google Vids](https://useapi.net/docs/api-google-vids-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration) 生成 Veo 3.1 和 Gemini Omni Flash 视频，并在 Google Flow 生成 Nano Banana 图片。Google AI 付费套餐可将 10 秒以内的片段免费放大到 1080p。也可用自己的 [Kling](https://useapi.net/docs/api-kling-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration) 账号生成 Kling 视频和图片，或用 [Dreamina](https://useapi.net/docs/api-dreamina-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration) 账号生成 Seedance 视频。
- [x] 支持通过 [Yir](https://yir.ai/models) 用一个 API Key 调用 Seedance、Wan、Kling、MiniMax H3 等文生视频模型。Yir 按实际执行渠道的公开价计费，某个渠道失败时可在其他渠道重试同一任务。
- [x] 支持通过 [ImagineArt](https://platform.imagine.art/docs) 用一个 API Key 调用 Seedance、Kling、MiniMax H3 Turbo、Happy Wan 等文生视频模型。
- [x] 支持通过 [MartLLM](https://martllm.com/models?type=video) 用一个 API Key 调用 PixVerse、HappyWan 等文生视频模型。每段生成前先询价，扣费不超过你设置的单段上限。
- [x] 支持通过 [loopling](https://loopling.ai/developers) 用一个 API Key 调用 Seedance、Kling、PixVerse 等文生视频模型。
- [x] 支持通过 [Studio Router](https://studiorouter.com/models) 用一个 API Key 调用 Muse Video、Wan、Seedance、Kling、MiniMax H3 等文生视频模型。每段素材由该模型最便宜的供应商执行并按其价格计费，无需订阅，失败的任务不收费。
- [x] 支持通过 [BeatAPI](https://beatapi.io/docs/video-api) 用一个 API Key 调用 Muse Video 2、HappyWan、Kling V4 Flash、Seedance 2.6 Flash 等文生视频模型。
- [x] 支持通过 [lxmone.xyz](https://lxmone.xyz/docs/) 用一个 API Key 调用 Seedance 2.6、Wan 3.0、Kling 4.5、MiniMax H3 等文生视频模型。
- [x] 支持通过 [OpenAI 兼容文生图](https://platform.openai.com/docs/guides/image-generation) 接入云端服务、自定义图片网关或配套的 [本地 SDXL 图片服务](docs/local-image-server/README.md)。本地及生成图片均可保持静止或添加缓慢缩放效果。
- [x] 支持通过 [OpenAI - Codex 生图](docs/codex-provider.md) 生成图片，可复用 ChatGPT 登录并单独选择生图模型。账号及所选模型需具备生图权限。
- [x] 支持通过 [ClipCloud](https://clipcloud.cliplabs.top/) 为每个脚本片段生成一张 AI 图片，提供 35 种风格。每个 Key 每天有 25 张免费图片，付费图片每张 $0.0005 起。
- [x] 支持调整片段时长、播放速度和转场，选择裁剪填满或留边适配，以及随机或顺序匹配素材。
- [x] 支持通过 [TwelveLabs](https://playground.twelvelabs.io/) 按视频主题重排素材搜索词。

### 配音、字幕与配乐

- [x] 支持自动配音、上传配音和无配音三种方式，并提供音色试听与完整配音预览
- [x] 集成 **Edge TTS（免费、无需 API Key）**、Azure Speech、SiliconFlow、Google Gemini、小米 MiMo、MiniMax、ElevenLabs、Chatterbox、Kokoro、Fish Audio、ModelBest VoxCPM 和 Aniwaffle 等配音服务
- [x] 支持 ModelBest VoxCPM 参考音频声音克隆；Edge TTS 支持用 `[pause: 2s]` 等标签控制口播停顿
- [x] 支持通过 [useapi.net](https://useapi.net/docs/api-kling-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration) 配音（Kling 文字转语音，所有 Kling 套餐均免费；Google Vids 音色；你自己的 Hailuo/MiniMax 账号上的 MiniMax 音色；Mureka 音色）和 AI 背景音乐（[Google Flow Music](https://useapi.net/docs/api-flowmusic-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration)，Lyria，每次请求 1 到 2 首歌（使用第一首），消耗 Google Flow Music 套餐的额度，Google AI 套餐已包含；[ACE Music](https://useapi.net/docs/api-acemusic-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration)，其中 ACE-Step 歌曲不消耗 ACE Music 积分；[Mureka](https://useapi.net/docs/api-mureka-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration)；[MiniMax](https://useapi.net/docs/api-minimax-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration)；[TemPolor](https://useapi.net/docs/api-tempolor-v1?utm_source=moneyprinterturbo&utm_medium=referral&utm_campaign=mpt-integration)）
- [x] 支持使用 TTS 时间戳或本地 Whisper 自动生成字幕，提供整句、逐词显示及弹簧弹出动画，并可调整字体、位置、颜色、大小、描边和背景样式
- [x] 支持随机配乐、预设歌曲试听和本地音乐上传，也可通过 [Sonilo](https://platform.sonilo.com/dashboard) 或 [ElevenLabs Video-to-Music](https://elevenlabs.io/) 根据视频生成配乐，并独立控制音量

### 成片与发布

- [x] 支持竖屏 `9:16（1080×1920）`、横屏 `16:9（1920×1080）` 和方形 `1:1（1080×1080）`
- [x] 支持一键 **跨平台发布**，生成完成后可自动上传至 **TikTok、Instagram 和 YouTube Shorts**
- [x] 发布时可由 LLM 生成标题、文案和话题标签，并配置 YouTube 可见性与是否面向儿童
- [x] 提供独立 CLI 的[本地视频项目](docs/video-projects.md)，支持场景修改、版本比较和复用未变更的渲染产物

### 视频生成机制

MoneyPrinterTurbo 是一个自动化剪辑流水线，默认并不是文生视频生成模型。一次典型生成流程如下：

1. **脚本** — 由 LLM 服务商根据主题生成脚本和画面关键词，或由你提供完整自定义脚本。
2. **素材** — 默认流程搜索现有的库存视频素材（Pexels、Pixabay、Coverr），使用你上传的本地图片/视频，或使用你在其他工具生成的素材。生成式素材是可选的，需通过已配置的素材来源接入：云端文生视频服务商（如 WaveSpeed、Seedance 或 OFox）、OpenAI 兼容文生图网关、内置的[本地 SDXL 图像服务器](docs/local-image-server/README.md)或 OpenAI - Codex 图像生成（见[视频与图片素材](#视频与图片素材)）。
3. **配音与字幕** — TTS 生成解说配音（Edge TTS 无需 API Key），字幕由 TTS 时间戳或 Whisper 转录生成。
4. **剪辑与渲染** — 裁剪片段时长以匹配解说、排列顺序、加字幕、混背景音乐，并渲染为最终的竖屏/横屏/方形视频。

因此在默认流程中，画面是*检索后剪辑组合*的，而不是由 Seedance、Wan、Kling 或 Sora 等模型逐帧生成的。如果你选择上述生成式素材来源，则由对应服务商生成片段，再通过同一条流水线剪辑。本地文生视频生成未内置；如需本地生成，可将文生图来源指向本地 OpenAI 兼容图像服务器（如内置的本地 SDXL 服务器），由 MoneyPrinterTurbo 为静态图添加运动效果，或将本地生成的片段作为本地素材导入。

## 作品展示 🎬

以下示例均由 MoneyPrinterTurbo 实际生成。

### 竖屏 9:16

<table width="100%">
<tr>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=03-zh-portrait-city-morning.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/03-zh-portrait-city-morning.jpg" width="180" alt="城市醒来的时刻"></a><br><strong>城市醒来的时刻</strong><br>中文 · 14 秒</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=05-zh-portrait-clean-energy.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/05-zh-portrait-clean-energy.jpg" width="180" alt="清洁能源的未来"></a><br><strong>清洁能源的未来</strong><br>中文 · 24 秒</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=07-zh-portrait-space-exploration.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/07-zh-portrait-space-exploration.jpg" width="180" alt="为什么我们仍要探索太空"></a><br><strong>为什么我们仍要探索太空</strong><br>中文 · 27 秒</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=17-zh-portrait-seed-journey.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/17-zh-portrait-seed-journey.jpg" width="180" alt="一粒种子的旅程"></a><br><strong>一粒种子的旅程</strong><br>中文 · 44 秒</td>
</tr>
<tr>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=09-en-portrait-future-robotics.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/09-en-portrait-future-robotics.jpg" width="180" alt="The Future of Everyday Robotics"></a><br><strong>The Future of Everyday Robotics</strong><br>English · 21 sec</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=11-en-portrait-small-habits.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/11-en-portrait-small-habits.jpg" width="180" alt="Small Habits, Lasting Change"></a><br><strong>Small Habits, Lasting Change</strong><br>English · 19 sec</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=13-en-portrait-creative-work.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/13-en-portrait-creative-work.jpg" width="180" alt="Making Space for Creative Work"></a><br><strong>Making Space for Creative Work</strong><br>English · 20 sec</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=15-en-portrait-coffee-science.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/15-en-portrait-coffee-science.jpg" width="180" alt="The Science Inside Coffee"></a><br><strong>The Science Inside Coffee</strong><br>English · 23 sec</td>
</tr>
</table>

### 横屏 16:9

<table width="100%">
<tr>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=02-zh-landscape-deep-ocean.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/02-zh-landscape-deep-ocean.jpg" width="280" alt="深海里的微光"></a><br><strong>深海里的微光</strong><br>中文 · 23 秒</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=04-zh-landscape-reading-power.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/04-zh-landscape-reading-power.jpg" width="280" alt="阅读如何塑造我们"></a><br><strong>阅读如何塑造我们</strong><br>中文 · 23 秒</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=06-zh-landscape-pour-over-coffee.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/06-zh-landscape-pour-over-coffee.jpg" width="280" alt="一杯手冲咖啡的细节"></a><br><strong>一杯手冲咖啡的细节</strong><br>中文 · 23 秒</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=08-zh-landscape-spring-journey.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/08-zh-landscape-spring-journey.jpg" width="280" alt="春天适合出发"></a><br><strong>春天适合出发</strong><br>中文 · 14 秒</td>
</tr>
<tr>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=10-en-landscape-ocean-conservation.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/10-en-landscape-ocean-conservation.jpg" width="280" alt="Why Ocean Conservation Matters"></a><br><strong>Why Ocean Conservation Matters</strong><br>English · 25 sec</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=14-en-landscape-sustainable-cities.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/14-en-landscape-sustainable-cities.jpg" width="280" alt="Designing More Sustainable Cities"></a><br><strong>Designing More Sustainable Cities</strong><br>English · 27 sec</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=16-en-landscape-mountain-perspective.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/16-en-landscape-mountain-perspective.jpg" width="280" alt="What Mountains Teach Us"></a><br><strong>What Mountains Teach Us</strong><br>English · 18 sec</td>
<td align="center" width="25%"><a href="https://harry0703.github.io/mpt-assets/?video=18-en-landscape-history-of-flight.mp4"><img src="https://github.com/harry0703/mpt-assets/releases/download/assets/18-en-landscape-history-of-flight.jpg" width="280" alt="A Brief History of Human Flight"></a><br><strong>A Brief History of Human Flight</strong><br>English · 59 sec</td>
</tr>
</table>

## 配置要求 📦

- 建议系统：Windows 10、macOS 11.0 或更高版本，以及主流 Linux 发行版
- 本地部署需要 Python 3.11 或更高版本，推荐使用 Python 3.11
- GPU 不是必需项，但如果你希望本地转录、更快的视频处理或更顺畅的批量生成体验，建议使用带显存的独立显卡

| 项目 | 最低配置 | 推荐配置        | 理想配置        |
| ---- | -------- | --------------- | --------------- |
| CPU  | 4 核     | 6 到 8 核       | 8 核及以上      |
| RAM  | 4 GB     | 8 GB            | 16 GB 及以上    |
| GPU  | 非必须   | 4 GB 显存及以上 | 8 GB 显存及以上 |

- 如果你主要依赖云端 LLM、云端 TTS 和在线素材源，CPU 与内存比 GPU 更重要
- 如果你启用 `faster-whisper`、批量生成或更重的本地处理链路，GPU 会明显提升速度

## 快速开始 🚀

### 推荐使用方式

- 想直接在桌面使用：[下载桌面版](#下载桌面版)
- 不想手动安装和配置：直接使用 AI Agent 生成视频
- 已有 Python 环境，想直接安装使用：[通过 pip 安装官方包](#通过-pip-安装官方包)
- 需要源码部署或二次开发：使用 `uv` 管理环境和依赖
- 想要隔离运行环境：优先使用 Docker 部署

### 下载桌面版

| 系统                                 | 下载                                                                                                                                | 启动方式                                                  |
| ------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------- |
| macOS 14 或更新版本（Apple Silicon） | [下载 ARM64 ZIP](https://github.com/harry0703/MoneyPrinterTurbo/releases/latest/download/MoneyPrinterTurbo-Desktop-macos-arm64.zip) | 解压后打开 `MoneyPrinterTurbo.app`                        |
| Windows（x64）                       | [下载 x64 ZIP](https://github.com/harry0703/MoneyPrinterTurbo/releases/latest/download/MoneyPrinterTurbo-Desktop-windows-x64.zip)   | 解压整个包，双击 `MoneyPrinterTurbo.exe`                  |
| Ubuntu 22.04（x64）                  | [下载 x64 ZIP](https://github.com/harry0703/MoneyPrinterTurbo/releases/latest/download/MoneyPrinterTurbo-Desktop-ubuntu-x64.zip)    | 用 `unzip` 解压，运行 `MoneyPrinterTurbo/bin/mpt-desktop` |

### 使用 AI Agent 生成视频

如果你的 AI Agent 支持读取 Skill 文档并操作本地终端，可以直接发送下面这段话。Agent 会自动完成安装、配置和视频生成；只有缺少必要的 API Key 时才会向你询问，完成后会返回生成的视频文件路径。目前支持 macOS 和 Windows。

```text
使用这个 Skill：https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/main/docs/skill/SKILL.md
帮我生成一个主题为“人工智能如何改变普通人的日常生活”的视频。
```

### 在 Google Colab 中运行

免去本地环境配置，点击直接在 Google Colab 中快速体验 MoneyPrinterTurbo

[![Open in Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/harry0703/MoneyPrinterTurbo/blob/main/docs/MoneyPrinterTurbo.ipynb)

## 安装部署 📥

### 通过 pip 安装官方包

官方 PyPI 包名为 **[mpt](https://pypi.org/project/mpt/)**，由 `harry0703` 维护。
PyPI 上名为 `MoneyPrinterTurbo` 的包由第三方维护。

无需克隆仓库，需要 Python 3.11 或更高版本，推荐使用 Python 3.11。

**① 创建并激活虚拟环境**

macOS / Linux：

```shell
python3 -m venv .venv
source .venv/bin/activate
```

Windows PowerShell：

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**② 安装并启动**

```shell
python -m pip install mpt
mpt webui
```

WebUI 会自动打开浏览器。指定端口且不自动打开浏览器时，运行
`mpt webui --port 8503 --headless`；使用 CLI 生成视频前，可查看 `mpt cli --help`。

**③ 配置服务与管理文件**

首次启动会自动创建 `config.toml`。使用在线模型、素材或语音服务前，请在 WebUI
基础设置中填写相应的 API Key。安装版默认将配置和生成文件保存在：

| 系统    | 数据目录                                                                  |
| ------- | ------------------------------------------------------------------------- |
| macOS   | `~/Library/Application Support/MoneyPrinterTurbo`                         |
| Windows | `%LOCALAPPDATA%\MoneyPrinterTurbo`                                        |
| Linux   | `~/.local/share/MoneyPrinterTurbo`，或 `$XDG_DATA_HOME/MoneyPrinterTurbo` |

可在启动前设置 `MPT_HOME` 更改目录，生成的视频位于其中的 `storage/tasks` 下。
后续升级时，在已激活的虚拟环境中运行 `python -m pip install --upgrade mpt`。

### 源码部署前提条件

- 本地部署需要 Python 3.11 或更高版本
- Windows 用户建议避免使用包含中文、特殊字符或空格的项目路径

#### ① 克隆代码

```shell
git clone https://github.com/harry0703/MoneyPrinterTurbo.git
```

#### ② 首次配置

首次启动时，项目会根据 `config.example.toml` 自动创建 `config.toml`，无需手动创建配置文件。使用云端大模型、在线素材或 AI 视频等服务前，请在 WebUI 的基础设置中填写对应的 API Key。

### Docker 部署 🐳

#### ① 启动 Docker

如果尚未安装 Docker，请先[下载并安装 Docker Desktop](https://www.docker.com/products/docker-desktop/)。

在 Linux 上仅安装 Docker Engine 时可能没有 Compose 插件，`docker compose` 会报错 `unknown command: docker compose`。请先运行 `docker compose version` 检查，必要时按 [Docker 官方文档](https://docs.docker.com/compose/install/linux/) 安装 Compose 插件。

Windows 用户可以参考微软的文档：

1. [安装 WSL](https://learn.microsoft.com/zh-cn/windows/wsl/install)
2. [在 WSL 中使用 Docker 容器](https://learn.microsoft.com/zh-cn/windows/wsl/tutorials/wsl-containers)

首次启动前，请先在 `MoneyPrinterTurbo` 目录中将 `config.example.toml` 复制为 `config.toml`，供容器挂载使用；已有配置时请保留原文件。

```shell
cd MoneyPrinterTurbo
docker compose -f docker-compose.release.yml up
```

> 默认推荐使用 `docker-compose.release.yml`，它会直接拉取 GitHub Container Registry 上的预构建镜像：`ghcr.io/harry0703/moneyprinterturbo:latest`。
> 如果你需要本地重新构建镜像，可以继续使用 `docker compose up`。
>
> `docker compose up` 会按 Dockerfile 本地构建，默认使用中国大陆的 apt/PyPI 镜像源（`DOCKER_BUILD_MIRROR=china`）。在中国大陆以外地区，这些镜像源可能无法连接或非常缓慢，apt 步骤可能长时间卡住。此时请改用 Debian/PyPI 官方镜像源构建：
>
> ```shell
> docker compose build --build-arg DOCKER_BUILD_MIRROR=default --build-arg PIP_USE_OFFICIAL=1
> docker compose up -d
> ```
>
> 如果主机的 IPv6 路由损坏，可在构建命令中追加 `--build-arg APT_FORCE_IPV4=true`。

#### ② 访问 WebUI

打开浏览器，访问 http://127.0.0.1:8501

#### ③ 访问 API 文档

打开浏览器，访问 http://127.0.0.1:8080/docs 或者 http://127.0.0.1:8080/redoc

> API 默认仅允许同源网页访问。只有独立网页前端需要从其他来源直接调用 API 时，才应通过环境变量 `CORS_ALLOWED_ORIGINS` 配置可信来源，例如 `http://localhost:3000,https://frontend.example.com`。curl、Postman、n8n 和其他服务端调用不受 CORS 限制。

### 手动部署 📦

#### ① 创建虚拟环境

推荐使用 [uv](https://docs.astral.sh/uv/) 管理 Python 环境和依赖。项目支持 Python 3.11 或更高版本，以下示例使用 Python 3.11。

```shell
git clone https://github.com/harry0703/MoneyPrinterTurbo.git
cd MoneyPrinterTurbo
uv python install 3.11
uv sync --frozen
```

如果你暂时不使用 `uv`，也可以继续使用 `venv + pip`

```shell
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

说明：

- `pyproject.toml` 是主依赖定义文件
- `uv.lock` 是锁文件，建议默认执行 `uv sync --frozen`
- `requirements.txt` 仅保留给旧的 `pip` 安装方式兼容使用

#### ② 启动 WebUI 🌐

注意需要到 MoneyPrinterTurbo 项目 `根目录` 下执行以下命令

###### Windows

```powershell
.\webui.bat
```

在 CMD 中也可以执行 `webui.bat`。
`webui.bat` 会优先使用项目 `.venv` 中的 Python。如果没有找到项目 Python，但已安装 `uv`，会自动切换为 `uv run streamlit`。
如需允许局域网内其他设备访问 WebUI，可以先执行 `set MPT_WEBUI_HOST=0.0.0.0`，再运行 `webui.bat`。

###### macOS 或 Linux

```shell
sh webui.sh
```

脚本会自动使用项目虚拟环境或 `uv`，并选择可用的本地端口。如需允许局域网内其他设备访问，可以执行：

```shell
MPT_WEBUI_HOST=0.0.0.0 sh webui.sh
```

启动后，会自动打开浏览器（如果打开是空白，建议换成 **Chrome** 或者 **Edge** 打开）

#### ③ 启动 API 服务 🚀

```shell
uv run python main.py
```

如果你已经手动激活了虚拟环境，也可以直接执行：

```shell
python main.py
```

#### ④ 纯命令行方式（无浏览器）⌨️

如果你无法使用浏览器或端口转发，可以直接在命令行生成视频。最简单的完整视频生成命令如下：

```shell
uv run python cli.py --video-subject "人工智能如何改变日常生活"
```

字幕样式和配音参数按以下优先级取值：**命令行显式参数 > `config.toml` 中
`[ui]` 保存的 WebUI 设置 > 内置默认值**。其余生成设置（如背景音乐、视频数量、
段落数量等）不会自动沿用 WebUI 的保存值。若 WebUI 中选择了上传自备音频，
命令行需要显式传入 `--custom-audio-file`，因为音频路径不会被保存。

如需查看完整命令、参数说明和使用方法，可以执行：

```shell
uv run python cli.py --help
```

如需顺序执行多个任务，可通过 `--batch-file` 提供 UTF-8 JSON 数组或 JSONL
清单。CLI 参数作为全局默认值，每个对象可覆盖 `VideoParams` 字段：

```shell
uv run python cli.py --batch-file ./tasks.json --stop-at video
```

清单最多包含 100 个任务且不超过 1 MiB。所有条目会在第一个任务启动前完成
参数与本地文件预检；单个任务运行失败不会阻止后续条目，结束后会输出统一的
JSON 汇总。清单中的相对自定义音频与本地素材路径以清单目录为基准。

## 配音、字幕与配乐 🎙️

### 语音合成

WebUI 中的 **Azure TTS V1** 基于 **Edge TTS**，免费且无需 API Key。项目同时支持 **Azure TTS V2**、**SiliconFlow TTS**、**Google Gemini TTS**、**小米 MiMo TTS**、**MiniMax TTS**、**ElevenLabs TTS**、自托管 **Chatterbox TTS**、自托管 **Kokoro TTS**、**Fish Audio TTS**、[ModelBest VoxCPM TTS](https://platform.modelbest.cn/console/docs/api/audio)、[Aniwaffle TTS](https://aniwaffle.com/docs)，以及无配音模式。

可直接在 WebUI 中选择 Provider 和音色，并按照界面提示填写所需凭据。Edge TTS 不需要 API Key；[Azure TTS V2](https://portal.azure.com/) 及其他云端服务需要对应平台的凭据。Edge TTS 音色可查看：[音色列表](./docs/voice-list.txt)。

ModelBest VoxCPM 需要填写 API Key 和支持 `speech_synthesis` 的模型 ID。服务以 SSE 返回 WAV 音频，项目会自动转换为视频流水线使用的 MP3。除了普通文本合成，还可以上传参考音频复刻说话人音色；开启“保留参考音频的节奏与情绪”后，默认复用这段音频并要求填写其准确逐字稿，也可另选一段节奏与情绪示范，通过 `prompt_audio` 和 `prompt_text` 延续演绎。WebUI 可使用本地 Whisper 自动生成可编辑的逐字稿草稿。上传文件最大 20 MiB，转换后的单个 WAV 最大 5 MiB。参考素材仅用于当前浏览器会话和任务，不写入配置、预设、任务历史或日志。

### 字幕生成

当前支持两种字幕生成方式：

- **edge**：使用 TTS 时间戳生成字幕，速度快，不需要 GPU，默认使用该模式。
- **whisper**：使用本地 `faster-whisper` 转写音频，适用于需要更准确字幕时间轴的场景。首次使用时需要下载模型。

在 `config.toml` 中修改 `subtitle_provider` 即可切换模式。Whisper 默认使用约 3 GB 的 `large-v3`；如需更小、更快的模型，可以使用约 1.6 GB 的 `large-v3-turbo`：

```toml
[app]
subtitle_provider = "whisper"

[whisper]
model_size = "large-v3-turbo"
```

> 首次使用 Whisper 时，程序会自动从 Hugging Face 下载模型。如果当前网络无法自动下载，可以从 [Hugging Face](https://huggingface.co/Systran/faster-whisper-large-v3) 手动下载 `whisper-large-v3`。

下载并解压后，将整个目录放到 `.\MoneyPrinterTurbo\models`，最终路径应为 `.\MoneyPrinterTurbo\models\whisper-large-v3`：

```
MoneyPrinterTurbo
  ├─models
  │   └─whisper-large-v3
  │          config.json
  │          model.bin
  │          preprocessor_config.json
  │          tokenizer.json
  │          vocabulary.json
```

### 背景音乐

用于视频的背景音乐，位于项目的 `resource/songs` 目录下。

> 当前项目里面放了一些默认的音乐，来自于 YouTube 视频，如有侵权，请删除。

### 字幕字体

用于视频字幕的渲染，位于项目的 `resource/fonts` 目录下，你也可以放进去自己的字体。

## 常见问题 🤔

<details>
<summary>RuntimeError: No ffmpeg exe could be found</summary>

通常情况下，ffmpeg 会被自动下载，并且会被自动检测到。
但是如果你的环境有问题，无法自动下载，可能会遇到如下错误：

```
RuntimeError: No ffmpeg exe could be found.
Install ffmpeg on your system, or set the IMAGEIO_FFMPEG_EXE environment variable.
```

此时可以从 [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) 下载 FFmpeg。解压后，将 `ffmpeg_path` 设置为实际安装路径即可。

```toml
[app]
# 请根据你的实际路径设置，注意 Windows 路径分隔符为 \\
ffmpeg_path = "C:\\Users\\harry\\Downloads\\ffmpeg.exe"
```

</details>

<details>
<summary>OSError: [Errno 24] Too many open files</summary>

这个问题是由于系统打开文件数限制导致的，可以通过修改系统的文件打开数限制来解决。

查看当前限制

```shell
ulimit -n
```

如果过低，可以调高一些，比如

```shell
ulimit -n 10240
```

</details>

<details>
<summary>Whisper 模型下载失败</summary>

```
LocalEntryNotFoundError: Cannot find an appropriate cached snapshot folder for the specified revision on the local disk and
outgoing traffic has been disabled.
To enable repo look-ups and downloads online, pass 'local_files_only=False' as input.
```

或者

```
An error occurred while synchronizing the model Systran/faster-whisper-large-v3 from the Hugging Face Hub:
An error happened while trying to locate the files on the Hub and we cannot find the appropriate snapshot folder for the
specified revision on the local disk. Please check your internet connection and try again.
Trying to load the model directly from the local cache, if it exists.
```

解决方法：[查看如何从 Hugging Face 手动下载模型](#字幕生成)

</details>

<details>
<summary>可以使用自己的素材、产品图或一致的虚拟角色吗？</summary>

自己的素材（包括产品图和自有视频片段）可以使用：将素材来源切换为本地上传，在 WebUI 中上传图片/视频（或使用 CLI/API 传入本地文件）。上传文件保存在 `storage/local_videos` 目录，并像库存素材一样被剪辑进视频。

MoneyPrinterTurbo 不能从文本生成一致的自定义角色（如 3D 吉祥物）。如需反复出现同一角色，请将该角色的图片/视频作为本地素材提供，或在支持参考图的生成式素材服务商中使用。

</details>

## 反馈建议 📢

- 可以提交 [issue](https://github.com/harry0703/MoneyPrinterTurbo/issues) 或者 [pull request](https://github.com/harry0703/MoneyPrinterTurbo/pulls)。

## 许可证 📝

点击查看 [`LICENSE`](LICENSE) 文件
