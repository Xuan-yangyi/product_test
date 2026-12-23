<template>
  <el-dialog v-model="progressVisible" title="软件升级" width="520px"
             :close-on-click-modal="false" :show-close="!busy">
    <div class="ota-head">
      <el-tag :type="stateType">{{ stateText }}</el-tag>
      <span class="ota-ver">
        {{ status.current_version || '' }} → {{ status.version || status.update?.latest_version || '' }}
      </span>
    </div>
    <el-progress :percentage="status.percent || 0" :stroke-width="14"
                 :status="status.state === 'failed' ? 'exception'
                          : status.state === 'done' ? 'success' : undefined" />
    <div class="ota-msg">{{ status.message || '准备中…' }}</div>
    <div v-if="status.error" class="ota-err">{{ status.error }}</div>
    <div class="ota-tip">
      升级过程中请勿断电；失败会自动回滚旧版本并重启服务。
    </div>
    <template #footer>
      <el-button v-if="!busy" type="primary" @click="progressVisible = false">关闭</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import http from '@/api/http'

const status = ref<any>({ state: 'idle', percent: 0, message: '', update: {} })
const progressVisible = ref(false)
let timer: number | undefined
let promptTimer: number | undefined
let checking = false
const prompted = new Set<string>()

const busy = computed(() => ['starting', 'downloading', 'verifying', 'extracting',
  'backing_up', 'installing', 'restarting', 'rolling_back'].includes(status.value.state))
const stateText = computed(() => ({
  idle: '空闲', starting: '准备', downloading: '下载中', verifying: '校验中',
  extracting: '解压中', backing_up: '备份中', installing: '安装中',
  restarting: '重启服务', rolling_back: '回滚中', done: '完成', failed: '失败',
} as Record<string, string>)[status.value.state] || status.value.state)
const stateType = computed(() => status.value.state === 'failed' ? 'danger'
  : status.value.state === 'done' ? 'success' : 'warning')

async function fetchStatus() {
  try {
    status.value = await http.get('/system/update/status', { silent: true } as any)
  } catch {
    // 升级重启期间 API 会短暂不可达，保留上一帧
  }
}

function startPolling() {
  if (timer) return
  timer = window.setInterval(async () => {
    await fetchStatus()
    if (!busy.value) {
      window.clearInterval(timer)
      timer = undefined
      if (status.value.state === 'done') {
        ElMessage.success(`升级完成：${status.value.version || ''}`)
        window.setTimeout(() => { progressVisible.value = false }, 2000)
      } else if (status.value.state === 'failed') {
        ElMessage.error(status.value.message || '升级失败')
      }
    }
  }, 1500)
}
function stopPolling() {
  if (timer) { window.clearInterval(timer); timer = undefined }
}

async function startUpdate() {
  try {
    status.value = await http.post('/system/update/start', {}, { silent: true } as any)
    progressVisible.value = true
    startPolling()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '启动升级失败')
  }
}

async function maybePrompt() {
  await fetchStatus()
  if (!busy.value && ['done', 'failed'].includes(status.value.state)) {
    progressVisible.value = true
  }
  if (busy.value) {
    progressVisible.value = true
    startPolling()
    return
  }
  const u = status.value.update || {}
  if (!u.available || !status.value.can_update || checking) return
  const ver = String(u.latest_version || '')
  if (!ver || prompted.has(ver)) return
  try {
    if (sessionStorage.getItem('otaPrompted:' + ver) === '1') return
  } catch { /* ignore */ }
  prompted.add(ver)
  checking = true
  try {
    await ElMessageBox.confirm(
      `发现新版本 ${ver}（当前 ${status.value.current_version}）\n\n` +
      (u.notes || '无更新说明') + '\n\n升级过程中服务会重启，请确认当前没有测试。',
      '软件版本更新',
      { type: 'success', confirmButtonText: '立即更新', cancelButtonText: '稍后提醒',
        distinguishCancelAndClose: true },
    )
    await startUpdate()
  } catch {
    try { sessionStorage.setItem('otaPrompted:' + ver, '1') } catch { /* ignore */ }
  } finally {
    checking = false
  }
}

onMounted(async () => {
  await maybePrompt()
  promptTimer = window.setInterval(maybePrompt, 60000)
})
onBeforeUnmount(() => {
  stopPolling()
  if (promptTimer) { window.clearInterval(promptTimer); promptTimer = undefined }
})
</script>

<style scoped>
.ota-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.ota-ver { font-size: 13px; color: var(--text-secondary); }
.ota-msg { margin-top: 10px; font-size: 13px; }
.ota-err { margin-top: 8px; font-size: 12px; color: var(--el-color-danger); white-space: pre-wrap; }
.ota-tip { margin-top: 12px; font-size: 12px; color: var(--text-secondary); }
</style>
