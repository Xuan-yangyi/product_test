<template>
  <div class="config-view">
    <div class="page-header">
      <h2 class="page-title">配置管理</h2>
      <div>
        <el-button @click="openNetworkDialog">
          <el-icon><Connection /></el-icon> 网络配置
        </el-button>
        <el-button type="primary" @click="showCreateDialog = true">
          <el-icon><Plus /></el-icon> 新建配置
        </el-button>
      </div>
    </div>

    <el-card shadow="never" class="section-card storage-card">
      <template #header>
        <div class="card-head">
          <span>数据保存位置</span>
          <el-tag size="small" type="info">
            可用 {{ storage?.free_gb ?? '-' }}G / 共 {{ storage?.total_gb ?? '-' }}G
          </el-tag>
        </div>
      </template>
      <el-form :inline="true">
        <el-form-item label="保存到">
          <el-select v-model="storageRoot" style="width: 420px" filterable>
            <el-option v-for="l in (storage?.locations || [])" :key="l.path" :value="l.path"
                       :label="`${l.path}（可用 ${l.free_gb}G / 共 ${l.total_gb}G）${l.note ? ' · ' + l.note : ''}`" />
          </el-select>
          <el-button type="primary" :loading="savingStorage" @click="saveStorage">保存</el-button>
        </el-form-item>
      </el-form>
      <div class="tip">
        测试日志、SN 抓拍图、AI 报告写到该目录下的 <code>log/</code>、<code>sn_captures/</code>、<code>ai_reports/</code>；
        数据库 <code>results.db</code> 仍保留在 /data。接入 SSD 并挂载后，挂载点会出现在下拉里；
        当前：日志 {{ storage?.logs_dir || '-' }}，抓拍 {{ storage?.captures_dir || '-' }}
      </div>
    </el-card>

    <!-- 工位 IP 配置（生产测试 / 接口测试 / 老化测试共用） -->
    <el-card shadow="never" class="section-card station-card">
      <template #header>
        <div class="card-head">
          <span>工位 IP 配置</span>
          <el-tag size="small" type="info">最多 10 个工位，IP 固定</el-tag>
        </div>
      </template>
      <el-table :data="stationForm" size="small" empty-text="还没有工位，点击下方「添加工位」">
        <el-table-column label="工位号" width="110">
          <template #default="{ row }">
            <el-input-number v-model="row.no" :min="1" :max="10" size="small" />
          </template>
        </el-table-column>
        <el-table-column label="名称" min-width="140">
          <template #default="{ row }"><el-input v-model="row.name" size="small" /></template>
        </el-table-column>
        <el-table-column label="固定 IP" min-width="180">
          <template #default="{ row }">
            <el-input v-model="row.ip" size="small" placeholder="192.168.150.11" />
          </template>
        </el-table-column>
        <el-table-column label="启用" width="80">
          <template #default="{ row }"><el-switch v-model="row.enabled" /></template>
        </el-table-column>
        <el-table-column width="70">
          <template #default="{ $index }">
            <el-button text type="danger" size="small" @click="stationForm.splice($index, 1)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="station-toolbar">
        <el-button size="small" :disabled="stationForm.length >= 10" @click="addStationRow">添加工位</el-button>
        <el-button size="small" type="primary" :loading="savingStations" @click="saveStations">保存工位配置</el-button>
        <span class="tip">工单任务创建生产/接口/老化测试时，按这里的固定 IP 下发。</span>
      </div>
    </el-card>

    <!-- TFTP 按客户端 IP 映射 root（多产品同时产测） -->
    <el-card shadow="never" class="section-card station-card">
      <template #header>
        <div class="card-head">
          <span>TFTP 按 IP 映射</span>
          <el-tag size="small" type="info">按 U-Boot ipaddr 匹配</el-tag>
        </div>
      </template>
      <el-table :data="tftpRootRows" size="small" empty-text="还没有映射，默认使用任务/产品 root">
        <el-table-column label="启用" width="80">
          <template #default="{ row }"><el-switch v-model="row.enabled" /></template>
        </el-table-column>
        <el-table-column label="客户端 IP" min-width="180">
          <template #default="{ row }">
            <el-input v-model="row.ip" size="small" placeholder="192.168.66.82" />
          </template>
        </el-table-column>
        <el-table-column label="TFTP Root" min-width="420">
          <template #default="{ row }">
            <el-input v-model="row.root" size="small"
                      placeholder="/data/product_test/data/Firmware/SE13" />
          </template>
        </el-table-column>
        <el-table-column width="70">
          <template #default="{ $index }">
            <el-button text type="danger" size="small"
                       @click="tftpRootRows.splice($index, 1)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="station-toolbar">
        <el-button size="small" @click="addTftpRootRow">添加映射</el-button>
        <el-button size="small" type="primary" :loading="savingTftpRoots"
                   @click="saveTftpRoots">保存 TFTP 映射</el-button>
        <span class="tip">
          同一个 69 端口按请求来源 IP 返回不同 root；IP 必须等于 U-Boot config.txt 的 ipaddr。
          映射目录不存在会自动创建，未命中时回退到任务/产品 root。
        </span>
      </div>
    </el-card>

    <!-- 工单平台（管理员配置，操作员只需在工单任务页输产测码） -->
    <el-card shadow="never" class="section-card station-card">
      <template #header>
        <div class="card-head">
          <span>工单平台</span>
          <el-tag size="small" :type="idhCfg.enabled ? 'success' : 'info'">
            {{ idhCfg.enabled ? '已启用' : '未启用' }}
          </el-tag>
        </div>
      </template>
      <el-form :inline="true" label-width="90px">
        <el-form-item label="平台地址">
          <el-input v-model="idhCfg.base_url" placeholder="http://<平台IP>:<端口>/api"
                    style="width: 360px" />
        </el-form-item>
        <el-form-item label="启用对接">
          <el-switch v-model="idhCfg.enabled" />
        </el-form-item>
        <el-form-item label="自动回填">
          <el-switch v-model="idhCfg.auto_fill" />
        </el-form-item>
        <el-form-item>
          <el-button size="small" type="primary" :loading="savingIdh" @click="saveIdhConfig">
            保存平台配置
          </el-button>
        </el-form-item>
      </el-form>
      <div class="tip">产测码由操作员在「工单任务」页输入，不在这里保存。</div>
    </el-card>

    <!-- 软件 OTA 升级 -->
    <el-card shadow="never" class="section-card station-card">
      <template #header>
        <div class="card-head">
          <span>软件升级</span>
          <el-tag size="small" type="info">当前版本 {{ ota.current_version || '-' }}</el-tag>
        </div>
      </template>
      <el-form :inline="true" label-width="100px">
        <el-form-item label="版本清单地址">
          <el-input v-model="ota.manifest_url" placeholder="http://123.56.73.173/product-test-ota/product_test_update.json"
                    style="width: 380px" />
        </el-form-item>
        <el-form-item label="定期检测">
          <el-switch v-model="ota.auto_check" />
        </el-form-item>
        <el-form-item label="间隔(小时)">
          <el-input-number v-model="ota.interval_hours" :min="0.25" :max="168" :step="0.5" />
        </el-form-item>
        <el-form-item>
          <el-button size="small" :loading="savingOta" @click="saveOtaConfig">保存</el-button>
          <el-button size="small" type="primary" :loading="checkingOta" @click="checkOta">检查更新</el-button>
        </el-form-item>
      </el-form>

      <el-alert v-if="otaStatus.update?.available" type="success" :closable="false" show-icon
                style="margin-bottom: 10px">
        <template #title>
          发现新版本 {{ otaStatus.update.latest_version }}（当前 {{ otaStatus.current_version }}）
        </template>
        <div style="white-space: pre-wrap; margin: 4px 0">{{ otaStatus.update.notes || '无更新说明' }}</div>
        <el-button size="small" type="primary" :loading="startingOta"
                   :disabled="!otaStatus.can_update" @click="startOta">立即更新</el-button>
        <span v-if="otaStatus.active_tests?.length" class="tip" style="margin-left: 8px">
          有测试任务运行中，暂不能升级
        </span>
      </el-alert>
      <el-alert v-else-if="otaStatus.check_error" type="warning" :closable="false" show-icon
                :title="otaStatus.check_error" style="margin-bottom: 10px" />

      <div v-if="otaStatus.state && otaStatus.state !== 'idle'" class="ota-progress">
        <div class="ota-line">
          <el-tag size="small" :type="otaStatus.state === 'failed' ? 'danger'
                    : otaStatus.state === 'done' ? 'success' : 'warning'">
            {{ otaStateText(otaStatus.state) }}
          </el-tag>
          <span class="tip">{{ otaStatus.message }}</span>
        </div>
        <el-progress :percentage="otaStatus.percent || 0" :stroke-width="12"
                     :status="otaStatus.state === 'failed' ? 'exception'
                              : otaStatus.state === 'done' ? 'success' : undefined" />
        <div v-if="otaStatus.error" class="tip" style="color: var(--el-color-danger)">
          {{ otaStatus.error }}
        </div>
      </div>
      <div class="tip">
        升级会重启产测服务；有测试任务运行时禁止升级。升级失败会自动回滚旧版本。
      </div>
    </el-card>

    <div class="profile-layout">
      <!-- 左侧 Profile 列表 -->
      <el-card shadow="never" class="profile-list-card">
        <template #header>配置列表 ({{ profiles.length }})</template>
        <el-empty v-if="profiles.length === 0" description="暂无配置，点击「新建配置」创建" :image-size="60" />
        <div
          v-for="p in profiles"
          :key="p.name"
          class="profile-item"
          :class="{ active: selectedName === p.name }"
          @click="selectProfile(p.name)"
        >
          <div class="profile-name">{{ p.name }}</div>
          <div class="profile-meta">
            <el-tag size="small" type="info" v-if="p.product_model">{{ p.product_model }}</el-tag>
            <span class="profile-date">{{ formatDate(p.updated_at || p.created_at) }}</span>
          </div>
        </div>
      </el-card>

      <!-- 右侧详情 -->
      <el-card shadow="never" class="profile-detail-card">
        <template #header>
          <div class="detail-header">
            <span>
              {{ selectedProfile?.name || '配置详情' }}
              <el-tag v-if="selectedProfile?.module_type" size="small" type="success" style="margin-left: 8px">
                {{ selectedProfile.module_type }}
              </el-tag>
            </span>
            <el-button v-if="selectedProfile" type="danger" size="small" plain @click="handleDelete">
              <el-icon><Delete /></el-icon> 删除
            </el-button>
          </div>
        </template>

        <el-tabs v-model="rightTab" class="right-tabs">
          <el-tab-pane label="配置详情" name="detail">
            <el-empty v-if="!selectedProfile" description="请选择左侧配置" :image-size="60" />
            <template v-else>

        <!-- DTS 配置 -->
        <div class="oem-section">
          <div class="section-toolbar">
            <span class="section-label">DTS_TYPE</span>
            <el-button size="small" type="primary" :loading="savingDts" :disabled="!selectedProfile"
                       @click="saveDts">保存 DTS</el-button>
          </div>
          <el-form :inline="true" size="small" style="margin-top: 8px">
            <el-form-item label="DTS">
              <el-select v-model="profileDts" filterable allow-create clearable style="width: 320px"
                         placeholder="选择或输入 DTS">
                <el-option-group v-for="(list, g) in dtsGroups" :key="g" :label="g">
                  <el-option v-for="d in list" :key="d" :label="d" :value="d" />
                </el-option-group>
              </el-select>
            </el-form-item>
          </el-form>
          <div class="dts-hint">保存在该模板的 OEMconfig.ini，供接口测试页 DTS 配置卡片读取</div>
        </div>

        <!-- OEM 配置 -->
        <div class="oem-section">
          <div class="section-toolbar">
            <span class="section-label">OEMconfig.ini</span>
            <el-upload
              :auto-upload="false"
              :on-change="handleOEMReplace"
              accept=".ini,.cfg,.conf"
              :show-file-list="false"
            >
              <el-button size="small" type="primary" plain>替换文件</el-button>
            </el-upload>
          </div>
          <div class="oem-content">
            <pre><code>{{ selectedProfile.oem_content || '(空)' }}</code></pre>
          </div>
        </div>

        <!-- 测试选项 -->
        <el-divider />
        <div class="test-options-section">
          <div class="section-toolbar">
            <span class="section-label">接口测试选项（已选 {{ testEnabledCount }}/{{ testCaseDefs.length }}）</span>
            <div class="test-actions">
              <el-button size="small" text @click="toggleAllTestOpts(true)" v-if="testEnabledCount < testCaseDefs.length">全选</el-button>
              <el-button size="small" text @click="toggleAllTestOpts(false)" v-if="testEnabledCount > 0">取消全选</el-button>
              <el-button size="small" type="primary" @click="saveTestOptions" :loading="savingOpts">保存测试选项</el-button>
            </div>
          </div>
          <div class="case-groups" v-if="testCaseGroups.length">
            <div v-for="group in testCaseGroups" :key="group.label" class="case-group">
              <div class="case-group-label">{{ group.label }}</div>
              <div class="case-group-items">
                <el-checkbox
                  v-for="c in group.cases"
                  :key="c.name"
                  v-model="testOpts[c.name]"
                  :label="c.label"
                />
              </div>
            </div>
          </div>
          <span v-else class="loading-hint">加载测试项目中...</span>
        </div>

            </template>
          </el-tab-pane>

          <el-tab-pane label="AI 配置" name="ai">
            <AiConfigPanel />
          </el-tab-pane>
        </el-tabs>
      </el-card>
    </div>

    <!-- 创建对话框 -->
    <el-dialog v-model="showCreateDialog" title="新建配置" width="500px" destroy-on-close>
      <el-form :model="createForm" label-width="100px">
        <el-form-item label="配置名称" required>
          <el-input v-model="createForm.name" placeholder="如 SE9-16-BP1-18" />
          <div class="form-tip">格式：产品型号-模块型号，如 SE9-16-BP1-18</div>
        </el-form-item>
        <el-form-item label="OEM 配置文件" required>
          <el-upload
            drag
            :auto-upload="false"
            :on-change="handleCreateFile"
            accept=".ini,.cfg,.conf"
            :limit="1"
          >
            <el-icon :size="40"><UploadFilled /></el-icon>
            <div class="upload-text">拖拽或点击上传 OEMconfig.ini</div>
          </el-upload>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="showCreateDialog = false">取消</el-button>
        <el-button type="primary" @click="handleCreate" :loading="creating">
          创建
        </el-button>
      </template>
    </el-dialog>

    <!-- 盒子自身网络配置（eth0 静态 IP） -->
    <el-dialog v-model="showNetDialog" title="网络配置（eth0 静态 IP）" width="520px" destroy-on-close>
      <el-alert type="warning" :closable="false" show-icon style="margin-bottom: 12px">
        <template #title>
          修改后 {{ netDelay }} 秒生效，当前页面会断开，请用新地址重新打开。
        </template>
        <div class="form-tip">
          产测结果保存在本机数据库；无网络时 IDH 回填会进入待回传队列，恢复后自动补传。
        </div>
      </el-alert>

      <el-form :model="netForm" label-width="90px">
        <el-form-item label="IP 地址" required>
          <el-input v-model="netForm.address" placeholder="如 10.80.40.68" />
        </el-form-item>
        <el-form-item label="子网掩码">
          <el-input v-model="netForm.netmask" placeholder="255.255.255.0 或 24" />
        </el-form-item>
        <el-form-item label="默认网关">
          <el-input v-model="netForm.gateway" placeholder="如 10.80.40.254" />
        </el-form-item>
        <el-form-item label="DNS">
          <el-input v-model="netForm.dns" placeholder="多个用逗号分隔，如 10.80.10.10,114.114.114.114" />
        </el-form-item>
        <el-form-item label="当前生效">
          <span class="form-tip">{{ netInfo.live_ip || '未知' }}</span>
        </el-form-item>
        <el-form-item label="上次应用" v-if="netInfo.apply_state?.status && netInfo.apply_state.status !== 'idle'">
          <el-tag :type="netInfo.apply_state.status === 'ok' ? 'success'
                          : netInfo.apply_state.status === 'applying' ? 'warning' : 'danger'" size="small">
            {{ netInfo.apply_state.status }}
          </el-tag>
          <span class="form-tip" style="margin-left: 8px">{{ netInfo.apply_state.message }}</span>
        </el-form-item>
      </el-form>

      <template #footer>
        <el-button @click="showNetDialog = false">取消</el-button>
        <el-button type="primary" :loading="savingNet" @click="saveNetwork">保存并应用</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { ref, reactive, computed, onMounted, onBeforeUnmount } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Delete, UploadFilled, Connection } from '@element-plus/icons-vue'
import { configApi } from '@/api/config'
import http from '@/api/http'
import AiConfigPanel from '@/components/AiConfigPanel.vue'

// ---- 盒子自身网络配置（eth0） ----
const showNetDialog = ref(false)
const savingNet = ref(false)
const netDelay = ref(3)
const netForm = reactive({ address: '', netmask: '', gateway: '', dns: '' })
const netInfo = reactive<any>({ live_ip: '', apply_state: null })

async function openNetworkDialog() {
  try {
    const res: any = await configApi.getNetwork()
    netInfo.live_ip = res?.current_ip || res?.self_ip || ''
    netInfo.apply_state = res?.apply_state || null
    netForm.address = res?.address || ''
    netForm.netmask = res?.netmask || ''
    netForm.gateway = res?.gateway || ''
    netForm.dns = (res?.dns || []).join(',')
    showNetDialog.value = true
  } catch (e: any) {
    ElMessage.error(e?.message || '读取网络配置失败')
  }
}

async function saveNetwork() {
  if (!netForm.address.trim()) {
    ElMessage.warning('请填写 IP 地址')
    return
  }
  try {
    await ElMessageBox.confirm(
      `将把 eth0 改为 ${netForm.address}，${netDelay.value} 秒后生效，当前页面会断开。继续？`,
      '确认修改网络', { type: 'warning', confirmButtonText: '保存并应用', cancelButtonText: '取消' }
    )
  } catch { return }

  savingNet.value = true
  try {
    const res: any = await configApi.updateNetwork({
      address: netForm.address.trim(),
      netmask: netForm.netmask.trim() || undefined,
      gateway: netForm.gateway.trim(),
      dns: netForm.dns.split(',').map(d => d.trim()).filter(Boolean),
    })
    netDelay.value = res?.delay_seconds ?? 3
    ElMessage.success(`已提交，${netDelay.value} 秒后生效：${res?.access_url || netForm.address}`)
    showNetDialog.value = false
  } catch (e: any) {
    ElMessage.error(e?.message || '保存失败')
  } finally {
    savingNet.value = false
  }
}

interface Profile {
  name: string
  product_model: string
  created_at: string
  updated_at: string
  oem_size: number
  oem_content?: string
  test_options?: Record<string, boolean>
}

// 测试项目中英文映射（与 InterfaceTestView 保持一致）
const caseLabelMap: Record<string, string> = {
  burn_emmc: '烧录eMMC',
  chip_type_check: '芯片型号检查',
  ddr_size_check: 'DDR容量检查',
  firmware_version_check: '固件版本检查',
  upload_test_files: '上传测试文件',
  burn_oem: '烧录OEM',
  led_check: 'LED检查',
  hdmi_check: 'HDMI检查',
  hdmi_camera_check: 'HDMI自动识别',
  phoenix_check: '凤凰端子检查',
  power_key_check: '电源键检查',
  reset_key_check: '复位键检查',
  rtc_cell_check: 'RTC电池检查',
  audio_check: '音频检查',
  sdcard_check: 'SD卡检测',
  audio_digital_loopback_check: '音频数字回环',
  can_loopback_check: 'CAN回环',
  fan_tach_check: '风扇转速',
  pcie_loopback_check: 'PCIE回环',
  usb1_uart0_loopback_check: 'USB1+UART0回环',
  usb0_rtc_uart_loopback_check: 'USB0+RTC UART回环',
  usb_check: 'USB检查',
  drive_check: '硬盘检查',
  eth_check: '以太网检查',
  '4g_check': '4G检查',
  '5g_check': '5G检查',
  wifi_check: 'WiFi检查',
  bluetooth_check: '蓝牙检查',
  emmc_check: 'eMMC检查',
  burn_board_sn: '烧录主板SN',
  burn_device_sn: '烧录设备SN',
  burn_mac: '烧录MAC',
  burn_sn: '烧录SN',
  rs232_check: 'RS232检查',
  rs485_check: 'RS485检查',
  io_check: 'IO检查',
  can_check: 'CAN检测',
  set_interface_flag: '设置接口标志',
  remove_test_files: '清理测试文件',
}

const profiles = ref<Profile[]>([])

// 数据保存位置（日志/抓拍/AI 报告）
const storage = ref<any>(null)
const storageRoot = ref('')
const savingStorage = ref(false)

async function loadStorage() {
  try {
    const res: any = await http.get('/config/storage', { silent: true } as any)
    storage.value = res
    storageRoot.value = res.root || ''
  } catch (e) { /* 忽略 */ }
}

// ---- 工位 IP 配置（生产/接口/老化测试共用） ----
const stationForm = ref<any[]>([])
const savingStations = ref(false)

async function loadStations() {
  try {
    const res: any = await http.get('/production/stations', { silent: true } as any)
    stationForm.value = (res?.stations || []).map((s: any) => ({ ...s }))
  } catch (e) { /* 忽略 */ }
}

function addStationRow() {
  if (stationForm.value.length >= 10) return
  const used = new Set(stationForm.value.map((r: any) => Number(r.no)))
  let no = 1
  while (used.has(no) && no <= 10) no++
  stationForm.value.push({ no: Math.min(no, 10), name: `工位${no}`, ip: '', enabled: true })
}

async function saveStations() {
  savingStations.value = true
  try {
    const res: any = await http.put('/production/stations',
      { stations: stationForm.value }, { timeout: 15000 } as any)
    stationForm.value = (res?.stations || []).map((s: any) => ({ ...s }))
    ElMessage.success('工位 IP 配置已保存')
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '保存工位配置失败')
  } finally {
    savingStations.value = false
  }
}

// ---- TFTP 按 IP 映射 ----
const tftpRootRows = ref<any[]>([])
const savingTftpRoots = ref(false)

async function loadTftpRoots() {
  try {
    const cfg: any = await http.get('/production/config', { silent: true } as any)
    const rows = cfg?.tftp?.peer_roots || []
    tftpRootRows.value = rows.map((r: any) => ({
      ip: r.ip || '', root: r.root || '', enabled: r.enabled !== false,
    }))
  } catch (e) { /* 忽略 */ }
}

function addTftpRootRow() {
  tftpRootRows.value.push({ ip: '', root: '', enabled: true })
}

async function saveTftpRoots() {
  const rows = tftpRootRows.value
  for (const r of rows) {
    if (!String(r.ip || '').trim() || !String(r.root || '').trim()) {
      ElMessage.warning('IP 和 TFTP Root 都不能为空')
      return
    }
  }
  savingTftpRoots.value = true
  try {
    await http.put('/production/config',
      { tftp: { peer_roots: rows.map((r: any) => ({
        ip: String(r.ip).trim(), root: String(r.root).trim(),
        enabled: r.enabled !== false,
      })) } }, { timeout: 15000 } as any)
    ElMessage.success('TFTP 映射已保存并生效')
    await loadTftpRoots()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '保存 TFTP 映射失败')
  } finally {
    savingTftpRoots.value = false
  }
}

// ---- 工单平台（管理员配置） ----
const idhCfg = reactive<any>({ base_url: '', enabled: false, auto_fill: true })
const savingIdh = ref(false)

async function loadIdhConfig() {
  try {
    const res: any = await http.get('/idh/config', { silent: true } as any)
    idhCfg.base_url = res?.base_url || ''
    idhCfg.enabled = !!res?.enabled
    idhCfg.auto_fill = res?.auto_fill !== false
  } catch (e) { /* 忽略 */ }
}

async function saveIdhConfig() {
  savingIdh.value = true
  try {
    await http.post('/idh/config', {
      base_url: idhCfg.base_url,
      enabled: idhCfg.enabled,
      auto_fill: idhCfg.auto_fill,
    }, { silent: true } as any)
    ElMessage.success('工单平台配置已保存')
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '保存平台配置失败')
  } finally {
    savingIdh.value = false
  }
}

// ---- 软件 OTA 升级 ----
const ota = reactive<any>({ current_version: '', manifest_url: '', auto_check: true, interval_hours: 6 })
const otaStatus = ref<any>({ state: 'idle', percent: 0, message: '', update: {}, can_update: true })
const savingOta = ref(false)
const checkingOta = ref(false)
const startingOta = ref(false)
let otaTimer: number | undefined

const OTA_STATE_TEXT: Record<string, string> = {
  idle: '空闲', starting: '准备', downloading: '下载中', verifying: '校验中',
  extracting: '解压中', backing_up: '备份中', installing: '安装中',
  restarting: '重启服务', rolling_back: '回滚中', done: '完成', failed: '失败',
}
function otaStateText(s: string) { return OTA_STATE_TEXT[s] || s || '空闲' }

async function loadOta() {
  try {
    const c: any = await http.get('/system/update/config', { silent: true } as any)
    ota.current_version = c?.current_version || ''
    ota.manifest_url = c?.manifest_url || ''
    ota.auto_check = c?.auto_check !== false
    ota.interval_hours = Number(c?.interval_hours || 6)
    await refreshOtaStatus()
  } catch { /* 忽略 */ }
}

async function refreshOtaStatus() {
  try {
    otaStatus.value = await http.get('/system/update/status', { silent: true } as any)
    if (['starting', 'downloading', 'verifying', 'extracting', 'backing_up',
         'installing', 'restarting', 'rolling_back'].includes(otaStatus.value.state)) {
      startOtaPolling()
    }
  } catch { /* 服务重启期间可能短暂失败 */ }
}

function startOtaPolling() {
  if (otaTimer) return
  otaTimer = window.setInterval(async () => {
    await refreshOtaStatus()
    if (!['starting', 'downloading', 'verifying', 'extracting', 'backing_up',
          'installing', 'restarting', 'rolling_back'].includes(otaStatus.value.state)) {
      stopOtaPolling()
    }
  }, 1500)
}
function stopOtaPolling() {
  if (otaTimer) { window.clearInterval(otaTimer); otaTimer = undefined }
}

async function saveOtaConfig() {
  savingOta.value = true
  try {
    const c: any = await http.post('/system/update/config', {
      manifest_url: ota.manifest_url,
      auto_check: ota.auto_check,
      interval_hours: ota.interval_hours,
    }, { silent: true } as any)
    ota.current_version = c?.current_version || ota.current_version
    ElMessage.success('升级配置已保存')
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '保存升级配置失败')
  } finally {
    savingOta.value = false
  }
}

async function checkOta() {
  checkingOta.value = true
  try {
    const r: any = await http.post('/system/update/check', {}, { timeout: 30000, silent: true } as any)
    if (r?.available) ElMessage.success(`发现新版本 ${r.latest_version}`)
    else ElMessage.success(`当前已是最新版本 ${r.current_version}`)
    await refreshOtaStatus()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '检查更新失败')
    await refreshOtaStatus()
  } finally {
    checkingOta.value = false
  }
}

async function startOta() {
  startingOta.value = true
  try {
    otaStatus.value = await http.post('/system/update/start', {}, { timeout: 30000, silent: true } as any)
    ElMessage.success('已开始升级，请勿断电')
    startOtaPolling()
  } catch (e: any) {
    ElMessage.error(e?.detail || e?.message || '启动升级失败')
  } finally {
    startingOta.value = false
  }
}

async function saveStorage() {
  if (!storageRoot.value) return
  savingStorage.value = true
  try {
    const res: any = await http.put('/config/storage', { root: storageRoot.value }, { silent: true } as any)
    storage.value = res
    ElMessage.success('数据保存位置已更新')
  } catch (e: any) {
    ElMessage.error(e?.response?.data?.detail || e?.message || '保存失败')
  } finally {
    savingStorage.value = false
  }
}
const selectedName = ref('')
const selectedProfile = ref<Profile | null>(null)
const showCreateDialog = ref(false)
const creating = ref(false)
const savingOpts = ref(false)
const savingDts = ref(false)
const profileDts = ref('')
const dtsGroups = ref<Record<string, string[]>>({})
const rightTab = ref('detail')

const createForm = ref({ name: '' })
let createFile: File | null = null

// 测试选项
const testCaseDefs = ref<{ name: string; label: string }[]>([])
const testOpts = reactive<Record<string, boolean>>({})
const testEnabledCount = computed(() => Object.values(testOpts).filter(Boolean).length)

// 测试用例分组定义
const caseGroupDefs: { label: string; names: string[] }[] = [
  { label: '烧录', names: ['burn_emmc', 'burn_oem', 'burn_board_sn', 'burn_device_sn', 'set_interface_flag'] },
  { label: '基础检查', names: ['chip_type_check', 'ddr_size_check', 'firmware_version_check', 'emmc_check'] },
  { label: '外设自动检查', names: ['audio_check', 'audio_digital_loopback_check', 'usb_check', 'sdcard_check', 'hdmi_camera_check', 'i2c_pmbus_check', 'i2c_rtc_check',
                                   'uart_loopback_check', 'can_loopback_check', 'fan_tach_check', 'pcie_loopback_check', 'usb1_uart0_loopback_check', 'usb0_rtc_uart_loopback_check', 'can_check', 'phoenix_check', 'rs232_check', 'rs485_check', 'io_check'] },
  { label: '网络检查', names: ['eth_check', '4g_check', '5g_check', 'wifi_check', 'bluetooth_check'] },
  { label: '存储/文件', names: ['drive_check', 'upload_test_files', 'remove_test_files'] },
  { label: '外设人工检查', names: ['led_check', 'hdmi_check', 'power_key_check', 'reset_key_check', 'rtc_cell_check'] },
]

const testCaseGroups = computed(() => {
  const caseMap = new Map(testCaseDefs.value.map((c: any) => [c.name, c]))
  return caseGroupDefs.map(group => ({
    label: group.label,
    cases: group.names.map(name => caseMap.get(name)).filter(Boolean),
  })).filter(g => g.cases.length > 0)
})

onMounted(async () => {
  loadStorage()
  loadStations()
  loadTftpRoots()
  loadIdhConfig()
  loadOta()
  await loadProfiles()
  loadDtsOptions()
})

onBeforeUnmount(() => { stopOtaPolling() })

async function loadDtsOptions() {
  try {
    const r: any = await http.get('/oem/rules')
    dtsGroups.value = r.dts_groups || {}
  } catch (e) {}
}

async function saveDts() {
  if (!selectedProfile.value || !profileDts.value) return
  savingDts.value = true
  try {
    const res: any = await configApi.updateProfileDts(selectedProfile.value.name, profileDts.value)
    selectedProfile.value.dts_type = profileDts.value
    selectedProfile.value.oem_content = res.oem_content || selectedProfile.value.oem_content
    ElMessage.success('DTS 已保存')
  } catch (e: any) {
    ElMessage.error('保存 DTS 失败: ' + (e?.detail || e?.message || '未知错误'))
  } finally {
    savingDts.value = false
  }
}

async function loadProfiles() {
  try {
    const res: any = await configApi.listProfiles()
    profiles.value = res.profiles || []
  } catch (e) {
    ElMessage.error('加载配置列表失败')
  }
}

async function loadTestCaseDefs(testType = 'se9_interface_test') {
  try {
    const res: any = await http.get(`/test-types/${testType}/cases`)
    const cases = res.cases || []
    testCaseDefs.value = cases
      .filter((c: any) => c.name !== 'burn_sn' && c.name !== 'burn_mac')
      .map((c: any) => ({
        name: c.name,
        label: caseLabelMap[c.name] || c.label || c.name,
      }))
  } catch (e) {}
}

async function selectProfile(name: string) {
  selectedName.value = name
  try {
    const res: any = await configApi.getProfile(name)
    selectedProfile.value = res
    rightTab.value = 'detail'
    // 按该配置的 test_type 加载用例（SE13 与 SE9 用例不同）
    await loadTestCaseDefs(res.test_type || 'se9_interface_test')
    applyTestOpts(res.test_options || {})
    profileDts.value = res.dts_type || ''
  } catch (e) {
    ElMessage.error('加载配置详情失败')
  }
}

function applyTestOpts(opts: Record<string, boolean>) {
  // 先清空所有
  for (const key of Object.keys(testOpts)) {
    delete testOpts[key]
  }
  // 应用 profile 中保存的选项（没有保存的默认 false）
  for (const c of testCaseDefs.value) {
    testOpts[c.name] = opts[c.name] ?? false
  }
}

function toggleAllTestOpts(enabled: boolean) {
  for (const c of testCaseDefs.value) {
    testOpts[c.name] = enabled
  }
}

async function saveTestOptions() {
  if (!selectedProfile.value) return
  savingOpts.value = true
  try {
    const opts: Record<string, boolean> = {}
    for (const c of testCaseDefs.value) {
      opts[c.name] = !!testOpts[c.name]
    }
    await configApi.updateProfileTestOptions(selectedProfile.value.name, opts)
    ElMessage.success('测试选项已保存')
    // 刷新 profile 数据
    selectedProfile.value.test_options = { ...opts }
  } catch (e: any) {
    ElMessage.error(e?.detail || '保存失败')
  } finally {
    savingOpts.value = false
  }
}

function handleCreateFile(file: any) {
  createFile = file.raw
}

async function handleCreate() {
  if (!createForm.value.name.trim()) {
    ElMessage.warning('请输入配置名称')
    return
  }
  if (!createFile) {
    ElMessage.warning('请上传 OEM 配置文件')
    return
  }
  creating.value = true
  try {
    await configApi.createProfile(createForm.value.name.trim(), createFile)
    ElMessage.success('创建成功')
    showCreateDialog.value = false
    createForm.value.name = ''
    createFile = null
    await loadProfiles()
    if (profiles.value.length > 0) {
      selectProfile(profiles.value[profiles.value.length - 1].name)
    }
  } catch (e: any) {
    ElMessage.error(e?.detail || '创建失败')
  } finally {
    creating.value = false
  }
}

async function handleOEMReplace(file: any) {
  const raw = file.raw
  if (!raw || !selectedProfile.value) return
  try {
    await configApi.updateProfileOEM(selectedProfile.value.name, raw)
    ElMessage.success('OEM 配置已更新')
    selectProfile(selectedProfile.value.name)
  } catch (e: any) {
    ElMessage.error(e?.detail || '更新失败')
  }
}

async function handleDelete() {
  if (!selectedProfile.value) return
  try {
    await ElMessageBox.confirm(
      `确定要删除配置「${selectedProfile.value.name}」吗？此操作不可恢复。`,
      '确认删除',
      { type: 'warning', confirmButtonText: '删除', cancelButtonText: '取消' }
    )
    await configApi.deleteProfile(selectedProfile.value.name)
    ElMessage.success('已删除')
    selectedProfile.value = null
    selectedName.value = ''
    await loadProfiles()
  } catch (e: any) {
    if (e !== 'cancel') {
      ElMessage.error(e?.detail || '删除失败')
    }
  }
}

function formatDate(iso: string): string {
  if (!iso) return ''
  return iso.slice(0, 16).replace('T', ' ')
}
</script>

<style scoped>
.config-view {
  max-width: 1100px;
  margin: 0 auto;
}
.page-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 20px;
}
.page-title {
  font-size: 22px;
  margin: 0;
  color: var(--text-primary);
}
.storage-card { margin-bottom: 16px; }
.station-card { margin-bottom: 16px; }
.station-toolbar { display: flex; align-items: center; gap: 10px; margin-top: 12px; }
.station-toolbar .tip { font-size: 12px; color: var(--text-secondary); }
.ota-progress { margin: 8px 0 12px; }
.ota-line { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.profile-layout {
  display: flex;
  gap: 20px;
}
.profile-list-card {
  width: 300px;
  flex-shrink: 0;
  background-color: var(--bg-card);
  border-color: var(--border-color);
}
.profile-detail-card {
  flex: 1;
  min-width: 0;
  background-color: var(--bg-card);
  border-color: var(--border-color);
}
.profile-item {
  padding: 12px;
  border-radius: 6px;
  cursor: pointer;
  margin-bottom: 4px;
  border: 1px solid transparent;
}
.profile-item:hover {
  background-color: var(--bg-secondary);
}
.profile-item.active {
  background-color: rgba(64, 158, 255, 0.12);
  border-color: var(--accent);
}
.profile-name {
  font-weight: 600;
  font-size: 14px;
  margin-bottom: 6px;
  color: var(--text-primary);
}
.profile-meta {
  display: flex;
  align-items: center;
  gap: 8px;
}
.profile-date {
  font-size: 12px;
  color: var(--text-secondary);
}
.detail-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-weight: 600;
  color: var(--text-primary);
}
.dts-hint {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 4px;
}
.oem-section {
  margin-bottom: 4px;
}
.section-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.section-label {
  font-weight: 600;
  font-size: 14px;
  color: var(--text-primary);
}
.oem-content {
  background: #1a2744;
  border: 1px solid var(--border-color);
  border-radius: 6px;
  padding: 16px;
  max-height: 360px;
  overflow: auto;
}
.oem-content pre {
  margin: 0;
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 13px;
  line-height: 1.6;
  font-family: 'Menlo', 'Consolas', monospace;
  color: #e0e0e0;
}
.oem-content pre code {
  color: #e0e0e0;
  font-family: inherit;
  font-size: inherit;
}
.test-options-section {
  margin-top: 4px;
}
.test-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}
.case-grid {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 16px;
  margin-top: 4px;
}
.case-groups {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(260px, 1fr));
  gap: 10px 16px;
  margin-top: 4px;
}
.case-group {
  min-width: 0;
}
.case-group-label {
  font-size: 12px;
  color: var(--accent);
  font-weight: 600;
  margin-bottom: 6px;
  padding-bottom: 4px;
  border-bottom: 1px solid var(--border-color);
}
.case-group-items {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.loading-hint {
  font-size: 13px;
  color: var(--text-secondary);
}
.form-tip {
  font-size: 12px;
  color: var(--text-secondary);
  margin-top: 4px;
}
.upload-text {
  color: var(--text-secondary);
  font-size: 14px;
  margin-top: 8px;
}
/* 右侧 Tab：配置详情 / AI 配置 */
.right-tabs :deep(.el-tabs__item) { color: var(--text-secondary); }
.right-tabs :deep(.el-tabs__item.is-active) { color: var(--text-primary); font-weight: 600; }
.right-tabs :deep(.el-tabs__active-bar) { background-color: var(--accent); }
</style>