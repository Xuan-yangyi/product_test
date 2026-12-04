<template>
  <div class="ai-config-panel">
      <el-form label-width="150px" style="max-width: 860px">
        <el-form-item label="API 端点">
          <el-input v-model="form.api_endpoint" placeholder="https://.../v1/chat/completions" />
        </el-form-item>
        <el-form-item label="模型">
          <el-input v-model="form.model" placeholder="如 DeepSeek-V4.1-Flash-1017" />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="form.api_key" type="password" show-password
                    :placeholder="keyPlaceholder" />
        </el-form-item>
        <el-form-item label="引擎偏好">
          <el-select v-model="form.provider" style="width: 220px">
            <el-option label="auto（Claude 优先，失败回退 API）" value="auto" />
            <el-option label="claude（仅本地 Claude CLI）" value="claude" />
            <el-option label="api（仅 API Key）" value="api" />
          </el-select>
        </el-form-item>
        <el-form-item label="max_tokens">
          <el-input-number v-model="form.max_tokens" :min="256" :max="32768" :step="256" />
        </el-form-item>
        <el-form-item label="temperature">
          <el-input-number v-model="form.temperature" :min="0" :max="2" :step="0.1" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="save" :loading="saving">保存并热加载</el-button>
          <el-button @click="testConn" :loading="testing">测试连接</el-button>
          <el-button @click="load" :loading="loading">重新加载</el-button>
        </el-form-item>
      </el-form>

      <el-alert :type="status.configured ? 'success' : 'warning'" :closable="false" class="status-box"
                :title="status.configured ? '当前配置已生效' : '尚未配置 API Key'">
        <div class="status-line">
          端点：<code>{{ status.endpoint || '-' }}</code> ·
          模型：<b>{{ status.model || '-' }}</b> ·
          引擎：<b>{{ status.provider || 'auto' }}</b> ·
          Key：<b>{{ status.has_key ? ('已配置 ' + status.key_hint) : '未配置' }}</b>
        </div>
        <div class="status-line">
          本地 Claude CLI：<el-tag size="small" :type="engine.claude_available ? 'success' : 'info'">
            {{ engine.claude_available ? '可用（优先）' : '不可用' }}
          </el-tag>
        </div>
      </el-alert>

      <div v-if="testResult" class="test-result">
        <el-alert :type="testResult.ok ? 'success' : 'error'" :closable="false"
                  :title="testResult.ok ? '连接成功' : '连接失败'">
          <div>模型：{{ testResult.model || '-' }} · 延迟：{{ testResult.latency_ms }} ms</div>
          <div v-if="testResult.ok">回复：{{ testResult.reply }}</div>
          <div v-else>错误：{{ testResult.error }}</div>
        </el-alert>
      </div>

      <p class="tips">
        提示：Key 保存在服务器 <code>cfg/ai_config.json</code>（权限 600，不回显完整值）。
        Claude CLI 可用时自动优先，失败回退 API；也可在「引擎偏好」强制指定。
      </p>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage } from 'element-plus'
import http from '@/api/http'

const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const status = ref<any>({})
const engine = ref<any>({ claude_available: false })
const testResult = ref<any>(null)

const form = reactive({
  api_endpoint: '',
  model: '',
  api_key: '',
  provider: 'auto',
  max_tokens: 4096,
  temperature: 0.7,
})

const keyPlaceholder = computed(() =>
  status.value.has_key
    ? `已配置（${status.value.key_hint || '****'}），留空保持不变`
    : '请输入 API Key')

onMounted(async () => {
  await load()
  try { engine.value = await http.get('/ai/summary/engine') } catch (e) {}
})

async function load() {
  loading.value = true
  try {
    const res: any = await http.get('/ai/config')
    status.value = res || {}
    form.api_endpoint = res.endpoint || ''
    form.model = res.model || ''
    form.provider = res.provider || 'auto'
    form.max_tokens = res.max_tokens || 4096
    form.temperature = res.temperature ?? 0.7
    form.api_key = ''
  } catch (e) {
  } finally {
    loading.value = false
  }
}

async function save() {
  saving.value = true
  testResult.value = null
  try {
    const payload: any = {
      api_endpoint: form.api_endpoint,
      model: form.model,
      provider: form.provider,
      max_tokens: form.max_tokens,
      temperature: form.temperature,
    }
    if (form.api_key.trim()) payload.api_key = form.api_key.trim()
    const res: any = await http.put('/ai/config', payload)
    status.value = res || {}
    form.api_key = ''
    ElMessage.success('AI 配置已保存并热加载')
  } catch (e: any) {
    ElMessage.error('保存失败: ' + (e?.detail || e?.message || '未知错误'))
  } finally {
    saving.value = false
  }
}

async function testConn() {
  testing.value = true
  testResult.value = null
  try {
    testResult.value = await http.post('/ai/config/test', null, { timeout: 60000 } as any)
  } catch (e: any) {
    testResult.value = { ok: false, latency_ms: 0, error: e?.detail || e?.message || '请求失败' }
  } finally {
    testing.value = false
  }
}
</script>

<style scoped>
.ai-config-panel { padding: 4px 4px 8px; }
.status-box { margin-top: 8px; }
.status-line { font-size: 13px; margin-top: 4px; line-height: 1.7; }
.status-line code { color: var(--text-primary); background: rgba(255, 255, 255, 0.08); padding: 1px 5px; border-radius: 3px; }
.test-result { margin-top: 12px; }
.tips { margin-top: 16px; font-size: 12px; color: var(--text-secondary); line-height: 1.7; }
.tips code { color: var(--text-primary); background: rgba(255, 255, 255, 0.08); padding: 1px 5px; border-radius: 3px; }
</style>