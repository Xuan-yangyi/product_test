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
        <el-button v-if="!connected" size="small" @click="connect">重连实时日志</el-button>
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
import { ref, onMounted, onUnmounted, reactive } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import TestProgress from '@/components/TestProgress.vue'
import LogViewer from '@/components/LogViewer.vue'
import InteractDialog from '@/components/InteractDialog.vue'
import { useWebSocket, type WSMessage } from '@/services/websocket'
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

const { connected, connect, disconnect } = useWebSocket(testId, receive)
const MAX_LOGS = 500
let revision = 0
let snapshot = 0

async function refresh() {
  const request = ++snapshot
  const before = revision
  try {
    const data: any = await testApi.getTest(testId)
    if (request !== snapshot) return
    // 等待 HTTP 时收到的新进度和人工确认优先，避免旧快照覆盖实时事件。
    if (before !== revision) {
      const steps = testInfo.value.steps || []
      testInfo.value = { ...data, ...testInfo.value }
      for (const step of data.steps || []) {
        if (!steps.some((s: any) => s.step_index === step.step_index)) steps.push(step)
      }
      testInfo.value.steps = steps.sort((a: any, b: any) => a.step_index - b.step_index)
    } else {
      testInfo.value = data
      if (data.pending_interaction?.request_id !== interactionRequest.value?.request_id) {
        interactionRequest.value = data.pending_interaction || null
      }
    }
  } catch { /* 全局请求拦截器展示错误 */ }
}

onMounted(() => {
  connect()
  refresh()
})

onUnmounted(() => {
  snapshot++
  disconnect()
})

function receive({ type, data }: WSMessage) {
  if (type === 'subscribed') {
    refresh()
    return
  }
  if (type === 'log') {
    logs.push(data as typeof logs[number])
    if (logs.length > MAX_LOGS) logs.shift()
    return
  }
  revision++
  if (type === 'step_update') {
    const steps = testInfo.value.steps ||= []
    const idx = steps.findIndex((s: any) => s.step_index === data.step_index)
    if (idx >= 0) steps[idx] = { ...steps[idx], ...data }
    else steps.push({ step_label: data.step_name, ...data })
    steps.sort((a: any, b: any) => a.step_index - b.step_index)
    testInfo.value.current_step = Math.max(testInfo.value.current_step || 0, data.step_index + 1)
    if (data.result !== 'running' && interactionRequest.value?.step_name === data.step_name) {
      interactionRequest.value = null
    }
  } else if (type === 'status_change') {
    testInfo.value.status = data.new
    if (['stopped', 'completed', 'failed', 'interrupted'].includes(data.new)) interactionRequest.value = null
    if (data.new === 'completed') ElMessage.success('测试完成')
    if (data.new === 'failed') ElMessage.error('测试失败')
  } else if (type === 'interaction') {
    interactionRequest.value = data
  }
}

async function handlePause() {
  await testApi.pauseTest(testId)
  if (testInfo.value.status === 'running') testInfo.value.status = 'paused'
}

async function handleResume() {
  await testApi.resumeTest(testId)
  if (testInfo.value.status === 'paused') testInfo.value.status = 'running'
}

async function handleStop() {
  try {
    await ElMessageBox.confirm('确定要停止测试吗？', '确认', { type: 'warning' })
    await testApi.stopTest(testId)
    await refresh()
  } catch (e) {}
}

async function handleInteraction(action: string, value?: string) {
  const pending = interactionRequest.value
  if (!pending) return
  revision++
  interactionRequest.value = null
  try {
    await testApi.sendInteraction(testId, { action, value, request_id: pending.request_id })
  } catch {
    await refresh()
  }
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
