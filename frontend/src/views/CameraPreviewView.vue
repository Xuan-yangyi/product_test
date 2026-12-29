<template>
  <div class="camera-preview">
    <!-- ① 顶部：档位 + 状态 + 调节完成 -->
    <div class="toolbar">
      <span class="label">亮度</span>
      <input type="range" v-model.number="br" min="0.5" max="1.5" step="0.05" style="width:90px;vertical-align:middle" />
      <span class="hint">{{ br.toFixed(2) }}</span>
      <span class="label" style="margin-left:10px">对比度</span>
      <input type="range" v-model.number="ct" min="0.5" max="1.5" step="0.05" style="width:90px;vertical-align:middle" />
      <span class="hint">{{ ct.toFixed(2) }}</span>
      <div class="spacer" />
      <span class="hint">子码流 768×572 · WebRTC 实时</span>

      <!-- 板子离线状态条：仅离线时出现。唯一的手动恢复入口，必须显眼。 -->
      <el-tag v-if="boardOffline" type="danger" effect="dark" style="margin-right:8px">板子未连接</el-tag>
      <el-button v-if="boardOffline" type="warning" size="small" @click="reconnectBoard">重连板子</el-button>

      <el-button type="primary" plain @click="openDeviceDialog()">相机 IP</el-button>
      <el-button type="success" @click="finishDialog = true">调节帮助</el-button>
    </div>

    <!-- ② 双路实时画面 (WebRTC) -->
    <div class="boards">
      <el-card v-for="s in ['front','back']" :key="'wr-'+s" shadow="never" class="board-card">
        <template #header>
          <div class="card-head">
            <span class="title">{{ sideLabel(s) }}
              <el-tag size="small" :type="s==='front' ? (frontOnline ? 'success' : 'info') : 'info'" effect="plain">{{ s==='front' ? (frontOnline ? '识别中' : '未就绪') : '仅预览' }}</el-tag>
              <span v-if="s==='front'" class="qr-tip">请将二维码放在红色框中的区域</span>
            </span>
          </div>
        </template>
        <div class="frame-wrap">
          <div v-if="s==='front' && (boardOffline || webrtcConnecting)" class="frame placeholder" style="position:absolute;inset:0;z-index:1;background:rgba(0,0,0,0.85);display:flex;align-items:center;justify-content:center;pointer-events:none">
            <div style="text-align:center">
              <template v-if="boardOffline">
                <p class="ph-main" style="color:#fff">板子未连接</p>
                <p class="ph-sub" style="color:#aaa">请点击上方「重连板子」</p>
              </template>
              <template v-else>
                <p class="ph-main" style="color:#fff">WebRTC 连接中...</p>
                <p class="ph-sub" style="color:#aaa">首次可能需要 5~10 秒</p>
              </template>
            </div>
          </div>
          <div v-if="s==='back' && backOffline" class="frame placeholder" style="position:absolute;inset:0;z-index:1;background:rgba(0,0,0,0.85);display:flex;align-items:center;justify-content:center;pointer-events:none">
            <div style="text-align:center">
              <p class="ph-main" style="color:#fff">后置相机离线</p>
              <p class="ph-sub" style="color:#aaa">相机未接入/不可达，接线后自动恢复</p>
            </div>
          </div>
          <div v-if="s==='front' && frontPassthrough && !boardOffline" class="passthrough-hint">
            前置转码失败，已切直通（HEVC）；部分客户端需专用播放器
          </div>
          <video :ref="el=>setVideoRef(s,el)" autoplay playsinline muted class="frame" @click="toggleFullscreen(s)" @loadedmetadata="updateQrGuide" style="cursor:pointer" :style="filterStyle" title="点击全屏" />
          <!-- 中心 25% 对位框：二维码落在这块区域里解码最稳（镜头中心成像最锐）。
               框按视频实际显示区域计算，兼容 16:9 / 4:3 与黑边。 -->
          <div v-if="s==='front' && guideStyle" class="qr-guide" :style="guideStyle" />
        </div>
      </el-card>
    </div>

    <!-- ③ 底部：最近抓拍回显（只读，不入库） -->
    <el-card shadow="never" class="capture-bar">
      <div class="cap-body">
        <span class="cap-label">最近抓拍</span>
        <el-tag v-if="cap.has" type="success" effect="dark" size="small" class="sn-status-tag">
          已识别设备 · 可以切换下一个设备
        </el-tag>
        <el-tag v-else type="info" effect="plain" size="small" class="sn-status-tag">
          等待识别设备…
        </el-tag>

        <!-- 点击放大：el-image 自带 preview，调机时用来核对 SN 小字 -->
        <el-image
          v-if="cap.has"
          :src="latestCaptureImageUrl(capTick)"
          :preview-src-list="[latestCaptureImageUrl(capTick)]"
          :preview-teleported="true"
          fit="contain"
          class="cap-thumb"
        >
          <template #error>
            <div class="cap-thumb-empty">取图失败</div>
          </template>
        </el-image>
        <div v-else class="cap-thumb cap-thumb-empty">暂无</div>

        <div class="cap-text">
          <template v-if="cap.has">
            <div class="cap-sn">SN: {{ cap.sn }}</div>
            <div class="cap-sub cap-meta">
              {{ cap.ts }}<span v-if="cap.score != null"> · 分 {{ cap.score.toFixed(3) }}</span>
            </div>
            <div class="cap-sub">
              已存板子，待上传产测系统
              <el-tooltip placement="top">
                <template #content>
                  本卡片只读板子上的文件，<b>不写数据库</b>，所以产测页「外观检测」<br />
                  看到的仍是 uploader 正式上传后的记录（约 5s 延迟）。
                </template>
                <el-icon class="cap-help"><QuestionFilled /></el-icon>
              </el-tooltip>
            </div>
          </template>
          <template v-else>
            <div class="cap-sub">板子上还没有已配对的抓拍图</div>
            <div class="cap-sub">镜头调好后识别到 SN 会自动出现在这里</div>
          </template>
        </div>

        <div class="spacer" />
      <span class="hint">子码流 768×572 · WebRTC 实时</span>
        <span class="cap-sub">点击缩略图放大 · 每 2s 自动刷新</span>
      </div>
    </el-card>

    <!-- ③ 第三路：屏幕（HDMI） —— 拍屏幕，用于判黑屏 / 调焦 -->
    <div class="boards boards-third">
      <el-card shadow="never" class="board-card">
        <template #header>
          <div class="card-head">
            <span class="title">屏幕（HDMI）
              <el-tag size="small" effect="plain"
                      :type="screenPass === null ? 'info' : (screenPass ? 'success' : 'danger')">
                {{ screenPass === null ? '等待画面' : (screenPass ? '有画面' : '黑屏') }}
              </el-tag>
            </span>
          </div>
        </template>
        <div class="frame-wrap">
          <video :ref="el=>setVideoRef('screen',el)" autoplay playsinline muted class="frame"
                 @click="toggleFullscreen('screen')" style="cursor:pointer" :style="filterStyle" title="点击全屏" />
        </div>
        <div class="screen-meta" v-if="screenStats">
          max={{ screenStats.max }} · 亮像素占比 {{ (screenStats.ratio * 100).toFixed(2) }}%
          · 均值 {{ screenStats.mean }}
        </div>
      </el-card>
    </div>

    <!-- 识别成功提示条（无交互，自动消失） -->
    <transition name="sn-banner">
      <div v-if="snBanner" class="sn-banner">
        <div class="sn-banner-line">现在这个设备识别到了</div>
        <div class="sn-banner-sn">SN号是：<span>{{ snBannerSn }}</span></div>
        <div class="sn-banner-hint">可以切换下一个设备</div>
      </div>
    </transition>

    <!-- ④ 相机 IP 设置：一个工位三台相机，多工位并排时三路 IP 必须互不相同 -->
    <el-dialog v-model="deviceDialog" title="相机 IP 设置" width="620px">
      <el-alert type="info" :closable="false" show-icon style="margin-bottom: 12px">
        <template #title>正面拍 SN 码 · 背面留证 · 屏幕拍 HDMI</template>
        多工位并排时同一网段会有多组相机，三路 IP 相同会让预览和识别串台 —— 保存前会校验。
      </el-alert>

      <div v-for="d in devices" :key="d.role" class="dev-row">
        <span class="dev-label">{{ d.label }}</span>
        <el-input v-model="deviceDraft[d.role]" placeholder="192.168.150.9" style="width: 200px" />
        <span class="dev-hint">{{ d.rtsp }}</span>
      </div>

      <el-alert v-if="deviceErrors.length" type="error" :closable="false" style="margin-top: 10px">
        <div v-for="(e, i) in deviceErrors" :key="i">{{ e }}</div>
      </el-alert>

      <template #footer>
        <el-button @click="deviceDialog = false">取消</el-button>
        <el-button type="primary" :disabled="deviceErrors.length > 0" :loading="deviceSaving"
                   @click="saveDevices">保存</el-button>
      </template>
    </el-dialog>

    <!-- ④ 调节帮助（V3.0：不再需要停预览/重启推流） -->
    <el-dialog v-model="finishDialog" title="调节帮助" width="620px">
      <el-alert type="success" :closable="false" show-icon style="margin-bottom: 14px">
        <template #title>识别已在后台同步运行，无需任何切换</template>
        V3.0 的预览与识别在<b>同一个进程</b>里，共享同一路相机解码 ——
        相机源仍只有一条连接。调镜头时识别照常在跑，抓到 SN 下方即出现图片。
      </el-alert>

      <div class="step">
        <div class="step-title">在板子上启动（含预览）</div>
        <div class="cmd" v-for="(line, i) in commands" :key="i">
          <code>{{ line }}</code>
          <el-button size="small" text @click="copy(line)">复制</el-button>
        </div>
      </div>

      <el-alert type="warning" :closable="false" style="margin-top: 10px">
        <template #title>万一预览影响识别：一键回退</template>
        在板子上给识别服务加 <code>--no-preview</code> 参数重启，即退回纯识别行为。
      </el-alert>

      <el-alert type="info" :closable="false" style="margin-top: 10px">
        预览服务在 .57 页面上只是显示。实际启停都在<b>板子</b>上敲命令，
        本页面不会去连板子、不保存任何凭据。
      </el-alert>

      <template #footer>
        <el-button @click="finishDialog = false">返回继续调机</el-button>
        <el-button type="primary" @click="goSnCapture">去「外观检测」看结果</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { QuestionFilled } from '@element-plus/icons-vue'
import {
  cameraApi, streamUrl, latestCaptureImageUrl, RES_OPTIONS,
  type CamStatus, type CamRes, type CamSide, type LatestCapture, type CameraDevice,
} from '@/api/camera'

const router = useRouter()
const br = ref(0.9)
const ct = ref(1.05)
const filterStyle = computed(() => ({
  filter: "brightness(" + br.value + ") contrast(" + ct.value + ")"
}))

// V4.0 WebRTC
const pcMap = new Map()
const videoRefs = new Map()
const webrtcConnecting = ref(true)
const boardUrlRef = ref('')
let lastFrontMode = 'transcode'

// —— 板子离线处理：完全停 + 手动恢复（不做任何自动重试）——
// 为什么不自动重试：板子没接时重试永远不会成功，只会刷日志/刷弹窗。
// 连续失败到阈值就停手，显示"板子未连接"，由用户点"重连板子"恢复。
const OFFLINE_THRESHOLD = 3     // 轮询/建流连续失败多少次判定离线并停手
const boardOffline = ref(false) // 真 => 页面显示离线条，所有轮询/重连已停
let whepFails = 0               // WebRTC 建流连续失败次数（两路合计）

function setVideoRef(c, el) { if (el) videoRefs.set(c, el) }

/** 正面预览的中心 25% 对位框。
 *  为什么是中心 25%：镜头中心成像最锐，实测同一块 85px 的码在画面中心锐度 4772（可解），
 *  在画面边缘只有 2613~3509（解不出）；且识别流程本来就优先扫中心 25%。
 *  为什么用 JS 算：预览是 object-fit:contain，子码流 4:3 放进 16:9 容器会左右留黑边，
 *  直接写 25% 的 CSS 会落在黑边上，必须按实际显示区域换算。 */
const guideStyle = ref(null)
function updateQrGuide() {
  const v = videoRefs.get('front')
  const wrap = v && v.parentElement
  if (!v || !wrap || !v.videoWidth || !v.videoHeight) return
  const cw = wrap.clientWidth, ch = wrap.clientHeight
  if (!cw || !ch) return
  const ar = v.videoWidth / v.videoHeight
  let dw = cw, dh = cw / ar
  if (dh > ch) { dh = ch; dw = ch * ar }
  const ox = (cw - dw) / 2, oy = (ch - dh) / 2
  guideStyle.value = {
    left: `${(ox + dw * 0.375) / cw * 100}%`,
    top: `${(oy + dh * 0.375) / ch * 100}%`,
    width: `${(dw * 0.25) / cw * 100}%`,
    height: `${(dh * 0.25) / ch * 100}%`,
  }
}
function stopWebRTC(c) { const p=pcMap.get(c); if(p){p.close();pcMap.delete(c)} const v=videoRefs.get(c); if(v)v.srcObject=null }
async function startWebRTC(c, u, delay) {
 if(delay>0) await new Promise(r=>setTimeout(r,delay))
 stopWebRTC(c)
 const pc=new RTCPeerConnection({iceServers:[]}); pcMap.set(c,pc); pc.addTransceiver('video',{direction:'recvonly'})
 pc.oniceconnectionstatechange=()=>{ const s=pc.iceConnectionState; if(s==='failed'||s==='disconnected'){console.warn('WebRTC '+c+' lost');stopWebRTC(c);onWebrtcFail(c,u)} }
 pc.ontrack=(ev)=>{ const v=videoRefs.get(c); if(v&&ev.streams[0]){v.srcObject=ev.streams[0];if(c==='front')webrtcConnecting.value=false} }
 try{ const o=await pc.createOffer(); await pc.setLocalDescription(o)
  await new Promise(r=>{if(pc.iceGatheringState==='complete')r();else{const ck=()=>{if(pc.iceGatheringState==='complete')r();else setTimeout(ck,200)};ck()}})
  const path = (c==='front' && frontPassthrough.value) ? 'cam_front_passthrough' : ('cam_'+c)
  const r=await fetch('/api/v1/camera/webrtc/whep/'+path,{method:'POST',headers:{'Content-Type':'application/sdp'},body:pc.localDescription.sdp})
  if(!r.ok)throw new Error('WHEP '+r.status); await pc.setRemoteDescription({type:'answer',sdp:await r.text()})
  console.log('WebRTC '+c+' connected'); whepFails=0
 }catch(e){console.warn('WebRTC '+c+':',e);stopWebRTC(c);onWebrtcFail(c,u)} }
// WebRTC 建流失败：累计到阈值就停手判离线，否则有限次温和重试(3s)。
function onWebrtcFail(c: string, u: string){
  if(boardOffline.value) return                 // 已判离线：彻底停，等手动重连
  whepFails++
  if(whepFails>=OFFLINE_THRESHOLD*2){            // 两路合计，阈值放宽一倍
    goOffline()                                  // 停所有轮询与重连
  } else {
    startWebRTC(c,u,3000)                         // 未到阈值前仍温和重试一次
  }
}
async function initWebRTC(){ try{ const cfg=await(await fetch('/api/v1/camera/webrtc/config')).json()
 boardUrlRef.value = cfg.boardUrl || ''
 for(const cn of cfg.cams) startWebRTC(cn,cfg.boardUrl, cn==='front'?1000:2000) }catch(e){console.error('WebRTC init:',e)} }


const res = ref<CamRes>('1080p')       // 默认 1080p：4K 单路 84Mbps、编码限速 5.7fps，
                                       // 观感延迟约 1.5-2s；1080p 约 1s，细节仍够核对 SN。
                                       // 要看铭牌小字可临时切 4K（上拉框内可选）。
const cameras = ref<CamStatus[]>([])
// 第三路（屏幕/HDMI）：直接从预览画面取样算亮度，不额外拉 RTSP 会话
// （相机并发会话有限，额外拉流会和预览抢连接）
const screenStats = ref<{ max: number; ratio: number; mean: number } | null>(null)
const screenPass = computed<boolean | null>(() => {
  const s = screenStats.value
  if (!s) return null
  return s.max >= 200 && s.ratio >= 0.005
})
let screenTimer: any = null
function sampleScreen() {
  const v = videoRefs.get('screen') as HTMLVideoElement | undefined
  if (!v || !v.videoWidth || v.readyState < 2) { screenStats.value = null; return }
  const W = 160, H = 120
  const cv = document.createElement('canvas')
  cv.width = W; cv.height = H
  const ctx = cv.getContext('2d', { willReadFrequently: true } as any)
  if (!ctx) return
  ctx.drawImage(v, 0, 0, W, H)
  let data: Uint8ClampedArray
  try { data = ctx.getImageData(0, 0, W, H).data } catch { return }
  // 与后端一致的 ROI：横向 30%~70%，纵向 25%~75%
  let max = 0, bright = 0, sum = 0, n = 0
  for (let y = Math.floor(H * 0.25); y < Math.floor(H * 0.75); y++) {
    for (let x = Math.floor(W * 0.3); x < Math.floor(W * 0.7); x++) {
      const i = (y * W + x) * 4
      const g = (data[i] * 0.299 + data[i + 1] * 0.587 + data[i + 2] * 0.114) | 0
      if (g > max) max = g
      if (g > 200) bright++
      sum += g; n++
    }
  }
  screenStats.value = n ? { max, ratio: bright / n, mean: Math.round(sum / n) } : null
}
const tick = ref(0)                    // 换值即强制 <img> 重连
const fps = ref(0)
const finishDialog = ref(false)

// —— 底部回显 ——
const cap = ref<LatestCapture>({ ok: true, has: false })
const capTick = ref(0)                 // 每次发现新抓拍就换值，逼 <img> 重取
let lastCapKey = ''                    // 去重用：SN+时间戳，避免每 2s 白刷一张图
let capInit = false                    // 首次轮询只回显不弹窗
const snBanner = ref(false)            // 识别成功提示条（无交互，自动消失）
const snBannerSn = ref('')
let snBannerTimer: number | undefined

const curResHint = computed(
  () => RES_OPTIONS.find((o) => o.value === res.value)?.hint ?? '',
)

// V3.0：不再有"停预览→重启推流"的步骤，一条命令起识别（预览随之内嵌启动）
const commands = [
  'sudo systemctl restart product-test-sn-monitor',
  'sudo systemctl status product-test-sn-monitor',
  'journalctl -u product-test-sn-monitor -f',
]

type ViewState = 'init' | 'running' | 'stalled' | 'stopped'

/** 由 V3.0 板子的 status 字段推导页面状态。
 *  V3.0 没有 state 字段 —— 板子那边只如实报告"这一路解码出没出帧"，
 *  "画面是不是新鲜"由前端按 age 判断（阈值给宽，调机时人不希望标签乱跳）。 */
function viewState(c: CamStatus | undefined): ViewState {
  if (!c) return 'init'
  if (c.err && !c.source_ok) return 'stopped'
  if (!c.source_ok) return 'init'
  if (c.age !== null && c.age > 5) return 'stalled'
  return 'running'
}

// 正面相机是否在线：离线时不再显示「识别中」，避免误以为正在识别
const frontOnline = computed<boolean>(() => {
  const c = cameras.value.find((x: any) => x.name === 'front')
  return !!(c && c.source_ok)
})
// 后置相机不可达：显式显示「离线」，不再黑屏/一直转圈
const backOffline = computed<boolean>(() => {
  const c = cameras.value.find((x: any) => x.name === 'back')
  return !!c && !c.source_ok
})
// 前置转码失败时 relay 报 mode=passthrough：改走 cam_front_passthrough 直通
const frontMode = computed<string>(() => {
  const c = cameras.value.find((x: any) => x.name === 'front')
  return String((c && (c as any).mode) || 'transcode')
})
const frontPassthrough = computed<boolean>(() => frontMode.value === 'passthrough')

function sideLabel(name: CamSide) {
  return name === 'front' ? '正面' : '背面'
}

function stateLabel(s: ViewState) {
  return {
    init: '相机未就绪',
    running: '已连接',
    stalled: '画面停滞',
    stopped: '已停止',
  }[s] ?? s
}

function tagType(s: ViewState) {
  if (s === 'running') return 'success'
  if (s === 'stalled') return 'warning'
  return 'info'
}

function copy(text: string) {
  navigator.clipboard?.writeText(text).then(
    () => ElMessage.success('已复制'),
    () => ElMessage.warning('复制失败，请手工选中'),
  )
}

function goSnCapture() {
  finishDialog.value = false
  router.push('/sn-captures')
}

/** 分辨率变化：先告诉板子切档，再重连 <img>（不重连的话浏览器还挂着旧流） */
async function onResChange(v: CamRes) {
  try {
    await cameraApi.setResolution(v)
    ElMessage.success('档位已切换，画面重连中')
  } catch (e: unknown) {
    ElMessage.error(extractErr(e, '档位切换失败'))
  }
  tick.value++
}

function reloadStreams() {
  tick.value++
  ElMessage.info('正在重连画面…')
}

/** 流断掉的那几路：<img> 一旦 error 不会自己重试，由下面的 keepalive 定时重连。 */
const failed = ref<Set<CamSide>>(new Set())

function onImgError(name: CamSide) {
  failed.value = new Set(failed.value).add(name)
}

function extractErr(e: unknown, fallback: string): string {
  const d = (e as { detail?: unknown })?.detail
  return typeof d === 'string' ? d : fallback
}

/** 轮询板子状态。V3.0 板子直接给编码帧数与平均耗时，
 *  比 V2 靠 frames 差值估算更准，所以这里只取结果不再自己算帧率。 */
async function poll() {
  if (boardOffline.value) return                 // 已离线：停表，不再轮询
  try {
    const r = await cameraApi.status()
    cameras.value = r.cameras
    fps.value = Math.round(r.fps_cap ?? 0)
    pollFails = 0                                 // 成功：清零离线计数
    // 前置模式切换（transcode <-> passthrough）：重建前置 WHEP，避免停在旧流
    const modeNow = String((r.cameras.find((c: any) => c.name === 'front') || {}).mode || 'transcode')
    if (modeNow !== lastFrontMode && r.boardUrl !== undefined) {
      // boardUrl 不在 status 里；沿用 initWebRTC 的 boardUrl 通过 ref 保存
    }
    if (modeNow !== lastFrontMode && boardUrlRef.value) {
      lastFrontMode = modeNow
      startWebRTC('front', boardUrlRef.value, 0)
    }
    // 该路已经能出帧了就把重连标记摘掉，让 <img> 自己接管
    if (failed.value.size) {
      const next = new Set(failed.value)
      for (const c of r.cameras) {
        if (c.source_ok && c.age !== null && c.age < 5 && next.has(c.name)) {
          next.delete(c.name)
        }
      }
      failed.value = next
    }
  } catch {
    // 静默：拦截器已跳过弹窗（silent），这里只累计失败
    cameras.value = cameras.value.map((c) => ({ ...c, source_ok: false, err: '' }))
    fps.value = 0
    if (++pollFails >= OFFLINE_THRESHOLD) { goOffline(); return }
  }
  pollTimer = window.setTimeout(poll, 2000)       // 在线才排下一轮
}

let pollTimer: number | undefined
let capTimer: number | undefined
let keepAliveTimer: number | undefined
let pollFails = 0

/** 判定板子离线：停掉所有定时器与 WebRTC 重连，显示离线条。不再发任何自动请求。 */
function goOffline() {
  boardOffline.value = true
  webrtcConnecting.value = false
  if (pollTimer) { window.clearTimeout(pollTimer); pollTimer = undefined }
  if (capTimer) { window.clearTimeout(capTimer); capTimer = undefined }
  for (const c of ['front', 'back']) stopWebRTC(c)
  console.warn('板子判定离线，已停止自动轮询，等待手动重连')
}

/** 唯一恢复入口：重置计数 + 清离线 + 重启轮询与 WebRTC。
 *  被"重连板子"按钮和 onMounted 调用 —— 保证进页面必探、点按钮必恢复。 */
function reconnectBoard() {
  boardOffline.value = false
  pollFails = 0
  whepFails = 0
  webrtcConnecting.value = true
  initWebRTC()
  tick.value++
  poll()
  pollCapture()
}

/** <img> 一旦 error 就彻底不干活了。定时换 tick 让它重连，直到板子那边恢复。 */
function keepAlive() {
  if (failed.value.size) tick.value++
}

/** 轮询板子上的最新抓拍（只读）。
 *  没抓到图时不报错、不弹消息 —— 调机阶段"还没有抓拍"是常态，不是故障。 */
async function pollCapture() {
  if (boardOffline.value) return                 // 已离线：停表
  try {
    const r = await cameraApi.latestCapture()
    cap.value = r
    const first = !capInit
    capInit = true
    if (r.has) {
      const key = `${r.sn}_${r.ts}`     // 只在真的换了新抓拍时才重取图
      if (key !== lastCapKey) {
        lastCapKey = key
        capTick.value++
        if (!first) {                   // 首次进页只回显，后续新识别提示
          snBannerSn.value = r.sn || ''
          snBanner.value = true
          if (snBannerTimer) window.clearTimeout(snBannerTimer)
          snBannerTimer = window.setTimeout(() => { snBanner.value = false }, 8000)
        }
      }
    } else {
      lastCapKey = ''
    }
  } catch {
    // 静默：空态由卡片自行显示；是否离线由 poll 统一判定
    cap.value = { ok: false, has: false }
  }
  updateQrGuide()
  if (!boardOffline.value) capTimer = window.setTimeout(pollCapture, 2000)
}

onMounted(() => {
  // 进页面即走恢复入口：建流 + 探一次状态/抓拍。失败会自动走 goOffline。
  reconnectBoard()
  keepAliveTimer = window.setInterval(keepAlive, 5000)
  // 屏幕亮度每 3s 从预览画面采一次（无需额外拉流，也不用点按钮）
  screenTimer = window.setInterval(sampleScreen, 3000)
})

onBeforeUnmount(() => {
  boardOffline.value = true          // 阻止在途请求回来后再排下一轮
  if (pollTimer) window.clearTimeout(pollTimer)
  if (capTimer) window.clearTimeout(capTimer)
  if (keepAliveTimer) window.clearInterval(keepAliveTimer)
  if (screenTimer) window.clearInterval(screenTimer)
  if (snBannerTimer) window.clearTimeout(snBannerTimer)
})
// —— 相机 IP 设置 ——
// 三路必须互不相同：多工位并排时同一网段会有多组相机，撞车会让预览和识别串台。
// 前端先拦一遍（即时反馈），后端保存时再校验一次（防止绕过页面直接调接口）。
const deviceDialog = ref(false)
const deviceSaving = ref(false)
const devices = ref<CameraDevice[]>([])
const deviceDraft = ref<Record<string, string>>({})

const IPV4_RE = /^(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(\.(25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/
const deviceErrors = computed(() => {
  const errs: string[] = []
  const seen = new Map<string, string>()
  for (const d of devices.value) {
    const ip = (deviceDraft.value[d.role] || '').trim()
    if (!ip) { errs.push(`${d.label}相机 IP 不能为空`); continue }
    if (!IPV4_RE.test(ip)) { errs.push(`${d.label}相机 IP 格式不对：${ip}`); continue }
    const prev = seen.get(ip)
    if (prev) errs.push(`${prev}与${d.label}相机 IP 相同（${ip}），三路必须不同`)
    else seen.set(ip, d.label)
  }
  return errs
})

async function openDeviceDialog() {
  try {
    const res = await cameraApi.devices()
    devices.value = res.devices
    deviceDraft.value = Object.fromEntries(res.devices.map((d) => [d.role, d.ip]))
    deviceDialog.value = true
  } catch {
    // http 拦截器已经弹过错误提示
  }
}

async function saveDevices() {
  if (deviceErrors.value.length) return
  const patch: Record<string, string> = {}
  for (const d of devices.value) {
    const ip = (deviceDraft.value[d.role] || '').trim()
    if (ip !== d.ip) patch[d.role] = ip
  }
  if (!Object.keys(patch).length) {
    ElMessage.info('IP 没有变化')
    return
  }
  deviceSaving.value = true
  try {
    const res = await cameraApi.saveDevices(patch)
    ElMessage.success(res.restart_required ? '已保存，重启预览服务后生效' : '已保存')
    deviceDialog.value = false
    tick.value++            // 让预览用新地址重连一次
  } finally {
    deviceSaving.value = false
  }
}
</script>

<style scoped>
.camera-preview {
  padding: 16px;
}
.toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.toolbar .label {
  color: var(--text-secondary);
  font-size: 14px;
}
.toolbar .hint {
  color: var(--text-secondary);
  font-size: 12px;
}
.spacer {
  flex: 1;
}
.boards {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
/* 第三路（屏幕）单独一行，占用与正面/背面相同的一格宽度 */
.boards-third {
  margin-top: 14px;
}
.screen-meta {
  margin-top: 6px;
  font-size: 12px;
  color: var(--text-secondary, #888);
}
.screen-err { color: #f56c6c; }
@media (max-width: 1100px) {
  .boards {
    grid-template-columns: 1fr;
  }
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
}
.card-head .title {
  font-size: 14px;
  font-weight: 600;
}
.passthrough-hint {
  position: absolute; left: 8px; bottom: 8px; z-index: 2;
  background: rgba(190, 110, 0, 0.92); color: #fff;
  font-size: 12px; padding: 2px 8px; border-radius: 4px;
}
.frame-wrap {
  position: relative;
  background: #000;
  border-radius: 4px;
  overflow: hidden;
  aspect-ratio: 16 / 9;
  display: flex;
  align-items: center;
  justify-content: center;
}
.qr-tip {
  margin-left: 10px;
  font-size: 13px;
  color: #ff4d4f;
}

.qr-guide {
  position: absolute;
  box-sizing: border-box;
  border: 2px solid #ff4d4f;
  /* 内外各描一条暗线：浅色背景下红框才看得清 */
  box-shadow: 0 0 0 1px rgba(0, 0, 0, 0.5), inset 0 0 0 1px rgba(0, 0, 0, 0.5);
  pointer-events: none;
  z-index: 2;
}

.frame {
  width: 100%;
  height: 100%;
  /* contain：调机要看全图，宁可留黑边也不裁切 */
  object-fit: contain;
  display: block;
}
.placeholder {
  color: #999;
  text-align: center;
  padding: 20px;
}
.ph-main {
  font-size: 16px;
  margin: 0 0 6px;
}
.ph-sub {
  font-size: 12px;
  margin: 0;
  word-break: break-all;
  max-width: 420px;
}
.meta {
  display: flex;
  gap: 14px;
  flex-wrap: wrap;
  margin-top: 8px;
  font-size: 12px;
  color: var(--text-secondary);
}

/* 底部抓拍回显横条：横着排，高度压到 ~120px，不抢上面双路画面的高度 */
.capture-bar {
  margin-top: 14px;
}
.capture-bar :deep(.el-card__body) {
  padding: 10px 14px;
}
.cap-body {
  display: flex;
  align-items: center;
  gap: 14px;
}
.cap-label {
  font-size: 14px;
  font-weight: 600;
  color: var(--text-secondary);
  flex-shrink: 0;
}
.cap-thumb {
  width: 142px;
  height: 80px;           /* 16:9，正好一排，不撑高整个横条 */
  border-radius: 4px;
  background: #000;
  flex-shrink: 0;
  cursor: zoom-in;
}
.cap-thumb-empty {
  display: flex;
  align-items: center;
  justify-content: center;
  color: #999;
  font-size: 12px;
  background: var(--bg-secondary, #f5f7fa);
  cursor: default;
}
.cap-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 260px;
}
.sn-status-tag {
  flex-shrink: 0;
}
.sn-banner {
  position: fixed;
  top: 18px;
  left: 50%;
  transform: translateX(-50%);
  z-index: 3000;
  pointer-events: none;
  text-align: center;
  padding: 12px 28px;
  border-radius: 8px;
  background: rgba(30, 120, 60, 0.95);
  color: #fff;
  box-shadow: 0 6px 24px rgba(0, 0, 0, 0.35);
}
.sn-banner-line {
  font-size: 14px;
  opacity: 0.9;
}
.sn-banner-sn {
  font-size: 18px;
  font-weight: 600;
  margin: 4px 0;
}
.sn-banner-sn span {
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 24px;
  letter-spacing: 1px;
}
.sn-banner-hint {
  font-size: 14px;
  opacity: 0.9;
}
.sn-banner-enter-active,
.sn-banner-leave-active {
  transition: opacity 0.25s ease;
}
.sn-banner-enter-from,
.sn-banner-leave-to {
  opacity: 0;
}
.cap-sn {
  font-size: 15px;
  font-weight: 600;
  /* 暗底卡片上 SN 是这一条的主角，用纯白高亮；继承主题色会偏灰看不清 */
  color: #fff;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  letter-spacing: 0.3px;
}
.cap-sub {
  font-size: 12px;
  color: var(--text-secondary);
}
/* SN 下方的时间/分数紧跟主角，比说明文字亮一档，形成层次 */
.cap-sub.cap-meta {
  color: #c8c8c8;
}
.cap-help {
  vertical-align: -2px;
  cursor: help;
  color: var(--text-secondary);
}
.step {
  margin-bottom: 14px;
}
.step-title {
  font-size: 13px;
  font-weight: 600;
  margin-bottom: 8px;
}
.cmd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  background: var(--bg-secondary, #f5f7fa);
  border-radius: 4px;
  padding: 6px 10px;
  margin-bottom: 6px;
}
.cmd code {
  font-size: 13px;
  user-select: all;
}
</style>

<style scoped>
.dev-row {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-bottom: 8px;
}
.dev-label {
  width: 48px;
  flex: none;
  color: #e0e0e0;
}
.dev-hint {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 12px;
  color: #9aa4b2;
}

/* V4.0.2: 暗蓝底卡片内文字统一亮色 */
.toolbar .label, .toolbar .hint, .cap-label, .cap-sub, .meta,
.card-head .title, .step-title, .cap-help, .placeholder
{ color: #e0e0e0 !important }
.toolbar .hint { color: #ccc !important }
.cap-sub.cap-meta { color: #d0d0d0 !important }
</style>
