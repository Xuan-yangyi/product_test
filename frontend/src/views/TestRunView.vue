<template>
  <div class="run-view">
    <el-page-header @back="$router.back()" :title="'返回'" :content="'测试执行'" />

    <div class="run-header">
      <div class="run-info">
        <h3>{{ testInfo?.test_type }} - {{ testInfo?.product_model }}</h3>
        <span class="run-id">ID: {{ testInfo?.test_id }}</span>
        <div v-if="testInfo?.params?.loop || testInfo?.params?.reboot" class="aging-params">
          <el-tag type="warning" size="small">循环: {{ testInfo.params.loop || 0 }} 次</el-tag>
          <el-tag type="danger" size="small" style="margin-left: 8px">重启: {{ testInfo.params.reboot || 0 }} 次</el-tag>
        </div>
      </div>
      <div class="run-actions">
        <el-button
          v-if="testInfo?.status === 'running'"
          type="warning"
          @click="handlePause"
        >
          暂停
        </el-button>
        <el-button
          v-if="testInfo?.status === 'paused'"
          type="success"
          @click="handleResume"
        >
          继续
        </el-button>
        <el-button
          v-if="testInfo?.status === 'running' || testInfo?.status === 'paused'"
          type="danger"
          @click="handleStop"
        >
          停止
        </el-button>
      </div>
    </div>

    <TestProgress
      :current="testInfo?.current_step || 0"
      :total="testInfo?.total_steps || 0"
      :steps="testInfo?.steps || []"
      :status="testInfo?.status || 'pending'"
    />

    <LogViewer :logs="logs" />

    <InteractDialog
      :request="interactionRequest"
      @response="handleInteraction"
    />
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted, onUnmounted, reactive, watch } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import TestProgress from '@/components/TestProgress.vue'
import LogViewer from '@/components/LogViewer.vue'
import InteractDialog from '@/components/InteractDialog.vue'
import { useWebSocket } from '@/services/websocket'
import { testApi } from '@/api/test'

const route = useRoute()
const testId = route.params.id as string

const testInfo = ref<any>({})
const logs = reactive<Array<{
  timestamp: string
  level: string
  source: string
  message: string
}>>([])
const interactionRequest = ref<any>(null)

const { connected, messages, connect, disconnect } = useWebSocket(testId)

// 按单调 seq 消费 WS 消息，不能用数组下标：旧消息会被裁剪
let lastSeq = 0
// 实时日志：WebSocket 只覆盖在线期间的推送，页面晚打开/刷新会丢日志。
// 通过 /tests/{id}/logs?after_seq= 增量补拉内存缓冲与落盘历史。
const logSeq = ref(0)
let logTimer: any = null
let statusTimer: any = null
let statusFailures = 0
const LOG_MAX = 3000
const logKeys = new Set<string>()

function logKey(item: { timestamp: string; source: string; message: string }): string {
  return `${item.timestamp}|${item.source}|${item.message}`
}

function appendLog(raw: any) {
  const item = {
    timestamp: raw?.timestamp || '',
    level: raw?.level || 'INFO',
    source: raw?.source || '',
    message: raw?.message || '',
  }
  const key = logKey(item)
  if (logKeys.has(key)) return
  logKeys.add(key)
  logs.push(item)
  if (logs.length > LOG_MAX) {
    const removed = logs.splice(0, logs.length - LOG_MAX)
    for (const r of removed) logKeys.delete(logKey(r))
  }
}

async function fetchLogs() {
  try {
    const res: any = await testApi.getRunLogs(testId, logSeq.value)
    const entries = res?.logs || []
    for (const e of entries) {
      const seq = Number(e.seq || 0)
      if (seq > 0) {
        if (seq <= logSeq.value) continue
        logSeq.value = seq
      }
      appendLog(e)
    }
  } catch (e) {
    // 测试对象可能已被清理，保留已有日志
  }
}

async function pollInteraction() {
  if (interactionRequest.value) return
  try {
    const res: any = await testApi.listPendingInteractions()
    const mine = (res?.interactions || []).find((i: any) => i.test_id === testId)
    if (mine) interactionRequest.value = mine
  } catch (e) {}
}

async function refreshTestInfo() {
  try {
    const res: any = await testApi.getTest(testId)
    statusFailures = 0
    testInfo.value = { ...(testInfo.value || {}), ...(res || {}) }
    const status = String(res?.status || '')
    if (['completed', 'failed', 'stopped'].includes(status)) {
      interactionRequest.value = null
      if (statusTimer) {
        clearInterval(statusTimer)
        statusTimer = null
      }
      if (logTimer) {
        clearInterval(logTimer)
        logTimer = null
      }
    } else {
      await pollInteraction()
    }
  } catch (e) {
    // 服务重启/测试被清理时保留上一帧；连续失败则停止轮询，避免无限刷请求
    statusFailures += 1
    if (statusFailures >= 10) {
      if (statusTimer) {
        clearInterval(statusTimer)
        statusTimer = null
      }
      if (logTimer) {
        clearInterval(logTimer)
        logTimer = null
      }
    }
  }
}

onMounted(async () => {
  connect()
  logTimer = setInterval(fetchLogs, 1500)
  statusTimer = setInterval(refreshTestInfo, 3000)
  await Promise.all([fetchLogs(), refreshTestInfo()])
})

onUnmounted(() => {
  if (logTimer) {
    clearInterval(logTimer)
    logTimer = null
  }
  if (statusTimer) {
    clearInterval(statusTimer)
    statusTimer = null
  }
  disconnect()
})

// WS 断线重连成功后补拉状态和日志，避免断线期间的 step/status/interaction 丢失
watch(connected, async (ok) => {
  if (ok) {
    await Promise.all([fetchLogs(), refreshTestInfo()])
  }
})

watch(messages, (msgs) => {
  for (const msg of msgs) {
    if (!msg || msg.seq <= lastSeq) continue
    lastSeq = msg.seq
    switch (msg.type) {
      case 'log':
        appendLog(msg.data)
        break
      case 'step_update':
        if (testInfo.value) {
          const steps = testInfo.value.steps || []
          const idx = steps.findIndex((s: any) => s.step_index === msg.data.step_index)
          if (idx >= 0) {
            steps[idx] = { ...steps[idx], ...msg.data }
          } else {
            steps.push(msg.data)
          }
          testInfo.value.steps = [...steps]
          // 更新 current_step
          if (msg.data.step_index !== undefined) {
            testInfo.value.current_step = msg.data.step_index + 1
          }
        }
        break
      case 'status_change':
        if (testInfo.value) {
          testInfo.value.status = msg.data.new
          if (msg.data.new === 'completed') {
            ElMessage.success('测试完成')
          } else if (msg.data.new === 'failed') {
            ElMessage.error('测试失败')
          }
        }
        break
      case 'interaction':
        interactionRequest.value = msg.data
        break
      case 'subscribed':
        break
    }
  }
})

async function handlePause() {
  await testApi.pauseTest(testId)
  testInfo.value.status = 'paused'
}

async function handleResume() {
  await testApi.resumeTest(testId)
  testInfo.value.status = 'running'
}

async function handleStop() {
  try {
    await ElMessageBox.confirm('确定要停止测试吗？', '确认', { type: 'warning' })
    await testApi.stopTest(testId)
    testInfo.value.status = 'stopped'
  } catch (e) {}
}

async function handleInteraction(action: string, value?: string) {
  await testApi.sendInteraction(testId, { action, value })
  interactionRequest.value = null
}
</script>

<style scoped>
.run-view {
  max-width: 1200px;
  margin: 0 auto;
}
.run-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin: 16px 0;
  padding: 16px;
  background-color: var(--bg-card);
  border: 1px solid var(--border-color);
  border-radius: var(--radius);
}
.run-info h3 {
  font-size: 18px;
  color: var(--text-primary);
}
.run-id {
  font-size: 12px;
  color: var(--text-secondary);
  font-family: var(--font-mono);
}
.aging-params {
  margin-top: 8px;
  display: flex;
  align-items: center;
}
.run-actions {
  display: flex;
  gap: 8px;
}
</style>
