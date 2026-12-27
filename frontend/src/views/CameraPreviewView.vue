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
      <el-tag v-else-if="failed.size" type="warning">{{ failedLabels }}预览未连接</el-tag>
      <el-button v-if="boardOffline || failed.size" type="warning" size="small" @click="reconnectBoard">
        {{ boardOffline ? '重连板子' : '重连画面' }}
      </el-button>

      <el-button type="success" @click="finishDialog = true">调节帮助</el-button>
    </div>

    <!-- ② 双路实时画面 (WebRTC) -->
    <div class="boards">
      <el-card v-for="s in sides" :key="'wr-'+s" shadow="never" class="board-card">
        <template #header>
          <div class="card-head">
            <span class="title">{{ sideLabel(s) }}
              <el-tag size="small" :type="s==='front' ? (frontOnline ? 'success' : 'info') : 'info'" effect="plain">{{ s==='front' ? (frontOnline ? '识别中' : '未就绪') : '仅预览' }}</el-tag>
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
          <video :ref="el=>setVideoRef(s,el)" autoplay playsinline muted class="frame" @click="toggleFullscreen(s)" style="cursor:pointer" :style="filterStyle" title="点击全屏" />
        </div>
      </el-card>
    </div>

    <!-- ③ 底部：最近抓拍回显（只读，不入库） -->
    <el-card shadow="never" class="capture-bar">
      <div class="cap-body">
        <span class="cap-label">最近抓拍</span>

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
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { QuestionFilled } from '@element-plus/icons-vue'
import {
  cameraApi, latestCaptureImageUrl,
  type CamStatus, type CamSide, type LatestCapture,
} from '@/api/camera'
import { openCamera, type CameraName } from '@/services/cameraStream'

const router = useRouter()
const br = ref(0.9)
const ct = ref(1.05)
const filterStyle = computed(() => ({
  filter: "brightness(" + br.value + ") contrast(" + ct.value + ")"
}))

const sides = ['front', 'back'] as const
const videoRefs = new Map<CameraName, HTMLVideoElement>()
const streams = new Map<CameraName, () => void>()
const failed = ref(new Set<CameraName>())
const failedLabels = computed(() => [...failed.value]
  .map(name => name === 'screen' ? '屏幕' : sideLabel(name)).join('、'))
const webrtcConnecting = ref(true)
const boardOffline = ref(false)
const OFFLINE_THRESHOLD = 3
let session: AbortController | undefined

function setVideoRef(name: CameraName, el: unknown) {
  if (el instanceof HTMLVideoElement) videoRefs.set(name, el)
  else videoRefs.delete(name)
}

async function toggleFullscreen(name: CameraName) {
  const video = videoRefs.get(name)
  if (!video) return
  try {
    if (document.fullscreenElement) await document.exitFullscreen()
    else await video.requestFullscreen()
  } catch {
    ElMessage.warning('当前窗口无法切换全屏')
  }
}

async function initWebRTC(controller: AbortController) {
  const { signal } = controller
  const timer = window.setTimeout(() => {
    if (!signal.aborted) goOffline()
  }, 10000)
  signal.addEventListener('abort', () => window.clearTimeout(timer), { once: true })
  try {
    const response = await fetch('/api/v1/camera/webrtc/config', { signal })
    if (!response.ok) throw new Error('预览配置读取失败')
    const { cams } = await response.json()
    if (signal.aborted) return
    for (const [name, video] of videoRefs) {
      if (!cams.includes(name)) continue
      streams.set(name, openCamera(name, video, state => {
        if (signal.aborted) return
        if (name === 'front') webrtcConnecting.value = state === 'connecting'
        if (state === 'offline') failed.value.add(name)
        if (failed.value.size === streams.size) goOffline()
      }))
    }
    if (!streams.size) goOffline()
  } catch {
    if (!signal.aborted) goOffline()
  } finally {
    window.clearTimeout(timer)
  }
}

const cameras = ref<CamStatus[]>([])
// 第三路（屏幕/HDMI）：直接从预览画面取样算亮度，不额外拉 RTSP 会话
// （相机并发会话有限，额外拉流会和预览抢连接）
const screenStats = ref<{ max: number; ratio: number; mean: number } | null>(null)
const screenPass = computed<boolean | null>(() => {
  const s = screenStats.value
  if (!s) return null
  return s.max >= 200 && s.ratio >= 0.005
})
let screenTimer: number | undefined
function sampleScreen() {
  const v = videoRefs.get('screen')
  if (!v || !v.videoWidth || v.readyState < 2) { screenStats.value = null; return }
  const W = 160, H = 120
  const cv = document.createElement('canvas')
  cv.width = W; cv.height = H
  const ctx = cv.getContext('2d', { willReadFrequently: true })
  if (!ctx) return
  let data: Uint8ClampedArray
  try {
    ctx.drawImage(v, 0, 0, W, H)
    data = ctx.getImageData(0, 0, W, H).data
  } catch {
    screenStats.value = null
    return
  }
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
const finishDialog = ref(false)

// —— 底部回显 ——
const cap = ref<LatestCapture>({ ok: true, has: false })
const capTick = ref(0)                 // 每次发现新抓拍就换值，逼 <img> 重取
let lastCapKey = ''                    // 去重用：SN+时间戳，避免每 2s 白刷一张图

// V3.0：不再有"停预览→重启推流"的步骤，一条命令起识别（预览随之内嵌启动）
const commands = [
  'sudo systemctl restart product-test-sn-monitor',
  'sudo systemctl status product-test-sn-monitor',
  'journalctl -u product-test-sn-monitor -f',
]

// 正面相机是否在线：离线时不再显示「识别中」，避免误以为正在识别
const frontOnline = computed<boolean>(() => {
  const c = cameras.value.find((x: any) => x.name === 'front')
  return !!(c && c.source_ok)
})

function sideLabel(name: CamSide) {
  return name === 'front' ? '正面' : '背面'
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

let pollTimer: number | undefined
let capTimer: number | undefined
let pollFails = 0

async function poll(signal: AbortSignal) {
  if (signal.aborted) return
  try {
    const response = await cameraApi.status(signal)
    if (signal.aborted) return
    cameras.value = response.cameras
    pollFails = 0
  } catch {
    if (signal.aborted) return
    cameras.value = []
    if (++pollFails >= OFFLINE_THRESHOLD) {
      goOffline()
      return
    }
  }
  pollTimer = window.setTimeout(() => poll(signal), 2000)
}

function stopPreview() {
  session?.abort()
  window.clearTimeout(pollTimer)
  window.clearTimeout(capTimer)
  window.clearInterval(screenTimer)
  streams.forEach(stop => stop())
  streams.clear()
  cameras.value = []
  screenStats.value = null
}

function goOffline() {
  stopPreview()
  boardOffline.value = true
  webrtcConnecting.value = false
}

function reconnectBoard() {
  stopPreview()
  session = new AbortController()
  boardOffline.value = false
  pollFails = 0
  failed.value.clear()
  webrtcConnecting.value = true
  initWebRTC(session)
  poll(session.signal)
  pollCapture(session.signal)
  screenTimer = window.setInterval(sampleScreen, 3000)
}

async function pollCapture(signal: AbortSignal) {
  if (signal.aborted) return
  try {
    const r = await cameraApi.latestCapture(signal)
    if (signal.aborted) return
    cap.value = r
    if (r.has) {
      const key = `${r.sn}_${r.ts}`     // 只在真的换了新抓拍时才重取图
      if (key !== lastCapKey) {
        lastCapKey = key
        capTick.value++
      }
    }
  } catch {
    if (signal.aborted) return
    cap.value = { ok: false, has: false }
  }
  capTimer = window.setTimeout(() => pollCapture(signal), 2000)
}

onMounted(reconnectBoard)
onBeforeUnmount(stopPreview)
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
/* V4.0.2: 暗蓝底卡片内文字统一亮色 */
.toolbar .label, .toolbar .hint, .cap-label, .cap-sub, .meta,
.card-head .title, .step-title, .cap-help, .placeholder
{ color: #e0e0e0 !important }
.toolbar .hint { color: #ccc !important }
.cap-sub.cap-meta { color: #d0d0d0 !important }
</style>
