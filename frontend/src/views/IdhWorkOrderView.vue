<template>
  <div class="idh-view">
    <h2 class="page-title">工单任务</h2>

    <!-- 产测码 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>输入产测码</span>
          <el-tag size="small" type="info">8 位字母数字</el-tag>
        </div>
      </template>
      <el-form :inline="true" @submit.prevent>
        <el-form-item label="产测码">
          <el-input v-model="codeInput" maxlength="8" show-password
                    placeholder="请输入 8 位产测码"
                    style="width: 260px"
                    @input="codeInput = (codeInput || '').toUpperCase()"
                    @keyup.enter="fetchOrder" />
        </el-form-item>
        <el-form-item>
          <el-button type="primary" :loading="loading" @click="fetchOrder">获取工单</el-button>
        </el-form-item>
      </el-form>
      <div class="hint">
        输入产测码后自动获取工单号、产品型号、SN、MAC 和 OEM 配置，并导入本机待测 SN。
      </div>
    </el-card>

    <!-- 历史工单 -->
    <el-card shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>历史工单（{{ history.length }}）</span>
          <el-button size="small" :loading="historyLoading" @click="loadHistory">刷新</el-button>
        </div>
      </template>
      <el-empty v-if="!history.length" description="还没有拉取过工单" :image-size="60" />
      <el-table v-else :data="history" size="small" empty-text="暂无历史工单">
        <el-table-column prop="test_code" label="产测码" width="130" />
        <el-table-column prop="wo_no" label="工单号" min-width="170" />
        <el-table-column prop="product_model" label="产品型号" min-width="120" />
        <el-table-column prop="sn_count" label="SN 数" width="80" />
        <el-table-column prop="updated_at" label="最近更新" width="170" />
        <el-table-column label="操作" width="150" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row.test_code)">查看结果</el-button>
            <el-button link type="primary" @click="loadSavedOrder(row.test_code)">载入</el-button>
          </template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 工单信息 -->
    <el-card v-if="order" shadow="never" class="section-card">
      <template #header>
        <div class="card-head">
          <span>工单信息</span>
          <div class="head-actions">
            <el-button size="small" :loading="filling" @click="fillResults">回填结果</el-button>
            <el-button size="small" @click="openDetail(order.test_code || codeInput)">历史结果</el-button>
            <el-button size="small" type="primary" @click="typeDialog = true">选择测试类型</el-button>
          </div>
        </div>
      </template>

      <el-descriptions :column="3" border size="small">
        <el-descriptions-item label="工单号">{{ order.wo_no || '-' }}</el-descriptions-item>
        <el-descriptions-item label="产测码">{{ order.test_code || codeInput || '-' }}</el-descriptions-item>
        <el-descriptions-item label="产品型号">{{ order.product_model || oem.product || '-' }}</el-descriptions-item>
        <el-descriptions-item label="待测 SN">{{ order.sn_count ?? order.sn_list?.length ?? 0 }}</el-descriptions-item>
        <el-descriptions-item label="IDH 生产商">{{ order.idh_id || '-' }}</el-descriptions-item>
        <el-descriptions-item label="终端客户">{{ order.customer_id || '-' }}</el-descriptions-item>
        <el-descriptions-item label="BOM 版本">{{ order.bom_ver || '-' }}</el-descriptions-item>
        <el-descriptions-item label="固件版本">{{ order.firmware_ver || '-' }}</el-descriptions-item>
        <el-descriptions-item label="本机导入">
          <el-tag v-if="importInfo" size="small" type="success">
            新增 {{ importInfo.inserted ?? 0 }} / 跳过 {{ importInfo.skipped ?? 0 }}
          </el-tag>
          <span v-else>-</span>
        </el-descriptions-item>
      </el-descriptions>

      <div v-if="order.oem_config" class="opts">
        <span class="opts-title">OEM 配置：</span>
        <el-tag v-for="(v, k) in order.oem_config" :key="k" size="small" class="opt-tag">
          {{ k }}={{ v }}
        </el-tag>
      </div>

      <div class="sn-head">
        <span>SN / MAC（{{ snRows.length }}）</span>
        <el-tag v-if="snRowsFromDevice" size="small" type="info">
          SE13：SN/MAC 由设备回读
        </el-tag>
        <el-button size="small" text @click="copySns">复制 SN</el-button>
      </div>
      <el-table :data="snRows" size="small" height="320" empty-text="工单暂无待测 SN">
        <el-table-column type="index" label="#" width="60" />
        <el-table-column label="SN" min-width="200">
          <template #default="{ row }">{{ snText(row) }}</template>
        </el-table-column>
        <el-table-column prop="device_sn" label="Device SN" min-width="180" />
        <el-table-column label="MAC0" min-width="160">
          <template #default="{ row }">{{ macText(row, 'mac0') }}</template>
        </el-table-column>
        <el-table-column label="MAC1" min-width="160">
          <template #default="{ row }">{{ macText(row, 'mac1') }}</template>
        </el-table-column>
      </el-table>
    </el-card>

    <!-- 历史工单结果 -->
    <el-dialog v-model="detailVisible" title="工单测试结果" width="1200px" destroy-on-close>
      <div v-if="detailData">
        <el-descriptions :column="3" border size="small">
          <el-descriptions-item label="产测码">{{ detailData.test_code }}</el-descriptions-item>
          <el-descriptions-item label="工单号">{{ detailData.wo_no || '-' }}</el-descriptions-item>
          <el-descriptions-item label="产品型号">{{ detailData.product_model || '-' }}</el-descriptions-item>
          <el-descriptions-item label="SN 数">{{ detailData.sn_count }}</el-descriptions-item>
          <el-descriptions-item label="最近更新" :span="2">{{ detailData.updated_at || '-' }}</el-descriptions-item>
        </el-descriptions>
        <div v-if="detailData.order?.oem_config" class="opts">
          <span class="opts-title">OEM 配置：</span>
          <el-tag v-for="(v, k) in detailData.order.oem_config" :key="k" size="small" class="opt-tag">
            {{ k }}={{ v }}
          </el-tag>
        </div>
        <el-table :data="detailData.items" size="small" height="420" style="margin-top: 12px">          <el-table-column label="SN" min-width="180" fixed>
            <template #default="{ row }">{{ snText(row) }}</template>
          </el-table-column>
          <el-table-column prop="device_sn" label="Device SN" min-width="180" />
          <el-table-column label="MAC0" min-width="150">
            <template #default="{ row }">{{ macText(row, 'mac0') }}</template>
          </el-table-column>
          <el-table-column label="MAC1" min-width="150">
            <template #default="{ row }">{{ macText(row, 'mac1') }}</template>
          </el-table-column>
          <el-table-column label="生产测试" min-width="140">
            <template #default="{ row }">
              <template v-if="row.production">
                <el-tag size="small" :type="tagType(row.production.state)">{{ row.production.state }}</el-tag>
                <div class="res-time">{{ row.production.finished_at || '-' }}</div>
                <div v-if="row.production.error" class="res-fail">{{ row.production.error }}</div>
              </template>
              <span v-else class="res-time">-</span>
            </template>
          </el-table-column>
          <el-table-column label="接口测试" min-width="140">
            <template #default="{ row }">
              <template v-if="row.interface">
                <el-tag size="small" :type="tagType(row.interface.state)">{{ row.interface.state }}</el-tag>
                <div class="res-time">{{ row.interface.time || '-' }}</div>
                <div v-if="row.interface.fail_items?.length" class="res-fail">
                  {{ row.interface.fail_items.join('；') }}
                </div>
              </template>
              <span v-else class="res-time">-</span>
            </template>
          </el-table-column>
          <el-table-column label="老化测试" min-width="140">
            <template #default="{ row }">
              <template v-if="row.aging">
                <el-tag size="small" :type="tagType(row.aging.state)">{{ row.aging.state }}</el-tag>
                <div class="res-time">{{ row.aging.time || '-' }}</div>
                <div v-if="row.aging.fail_items?.length" class="res-fail">
                  {{ row.aging.fail_items.join('；') }}
                </div>
              </template>
              <span v-else class="res-time">-</span>
            </template>
          </el-table-column>
        </el-table>

        <!-- 进行中任务实时进展：当前步骤 + 每个测试项 + 实时日志（2s 增量刷新） -->
        <div class="sn-head" style="margin-top: 14px">
          <span>进行中任务进展（{{ liveTasks.length }}）</span>
          <el-button size="small" text @click="refreshLive">刷新</el-button>
        </div>
        <el-empty v-if="!liveTasks.length" description="该工单当前没有运行中的工位任务" :image-size="50" />
        <template v-else>
          <el-table :data="liveTasks" size="small" style="margin-bottom: 8px">
            <el-table-column label="工位" min-width="150">
              <template #default="{ row }">{{ row.name || row.station_ip }}</template>
            </el-table-column>
            <el-table-column label="类型" width="100">
              <template #default="{ row }">{{ row._kind === 'production' ? '产测循环' : '接口循环' }}</template>
            </el-table-column>
            <el-table-column label="状态" width="100">
              <template #default="{ row }">
                <el-tag size="small" type="warning">{{ row.status }}</el-tag>
              </template>
            </el-table-column>
            <el-table-column label="当前步骤" min-width="180">
              <template #default="{ row }">
                {{ row._current_step || row.current_step || '-' }}
                <div v-if="row._test_step" class="res-time">{{ row._test_step }}</div>
              </template>
            </el-table-column>
            <el-table-column label="Device SN" min-width="170">
              <template #default="{ row }">
                {{ row.current_device_sn || row.current_sn || '-' }}
              </template>
            </el-table-column>
            <el-table-column label="测试进度" min-width="150">
              <template #default="{ row }">
                <span v-if="row._test_total">
                  {{ row._test_done }}/{{ row._test_total }}
                  <el-tag size="small" type="success" style="margin-left: 4px">PASS {{ row._passed || 0 }}</el-tag>
                  <el-tag size="small" type="danger" style="margin-left: 4px">FAIL {{ row._failed || 0 }}</el-tag>
                </span>
                <span v-else class="res-time">-</span>
              </template>
            </el-table-column>
            <el-table-column label="操作" width="110">
              <template #default="{ row }">
                <el-button link type="primary" size="small" @click="showLiveLogs(row)">查看进展</el-button>
              </template>
            </el-table-column>
          </el-table>

          <template v-if="liveDetail">
            <div class="hint" style="margin-bottom: 6px">
              {{ liveDetail.title }} · 当前步骤
              {{ liveDetail.current_step || '-' }}
              <span v-if="liveDetail.upload">
                · 上传 {{ liveDetail.upload.percent || 0 }}%（{{ livePhaseText(liveDetail.upload) }}）
              </span>
            </div>
            <el-progress v-if="liveDetail.upload"
                         :percentage="Math.min(100, Number(liveDetail.upload.percent || 0))"
                         :stroke-width="8" style="margin-bottom: 6px" />
            <el-table :data="liveDetail.steps" size="small" height="240"
                      empty-text="尚未产生步骤">
              <el-table-column label="#" width="50">
                <template #default="{ row }">{{ (row.step_index ?? 0) + 1 }}</template>
              </el-table-column>
              <el-table-column label="测试项" min-width="180">
                <template #default="{ row }">{{ row.step_label || row.step_name || '-' }}</template>
              </el-table-column>
              <el-table-column label="结果" width="90">
                <template #default="{ row }">
                  <el-tag size="small"
                          :type="row.result === 'pass' ? 'success'
                                 : row.result === 'fail' ? 'danger'
                                 : row.result === 'running' ? 'warning' : 'info'">
                    {{ liveResultText(row.result) }}
                  </el-tag>
                </template>
              </el-table-column>
              <el-table-column props="message" label="消息" min-width="280" show-overflow-tooltip>
                <template #default="{ row }">{{ row.message || '-' }}</template>
              </el-table-column>
            </el-table>
            <div class="sn-head" style="margin-top: 10px"><span>实时日志</span></div>
            <LogViewer :logs="liveLogs" />
          </template>
        </template>
      </div>
      <el-empty v-else description="加载中..." :image-size="60" />
      <template #footer>
        <el-button @click="openDetail(detailData?.test_code || '')">刷新</el-button>
        <el-button @click="detailVisible = false">关闭</el-button>
      </template>
    </el-dialog>
    <!-- 测试类型 -->
    <el-dialog v-model="typeDialog" title="选择测试类型" width="620px" destroy-on-close>
      <div class="type-list">
        <div class="type-option" @click="chooseKind('production')">
          <div class="type-name">生产测试</div>
          <div class="type-desc">烧录 OEM、切换 DTS、执行整机生产流程，按工位创建循环任务</div>
        </div>
        <div class="type-option" @click="chooseKind('interface')">
          <div class="type-name">接口测试</div>
          <div class="type-desc">按工位执行接口测试用例，结果自动回填 IDH</div>
        </div>
        <div class="type-option" @click="chooseKind('aging')">
          <div class="type-name">老化测试</div>
          <div class="type-desc">按工位启动老化任务，老化结果单独回填 IDH</div>
        </div>
      </div>
      <template #footer>
        <el-button @click="typeDialog = false">取消</el-button>
      </template>
    </el-dialog>

    <!-- 工位选择 -->
    <el-dialog v-model="stationDialog" :title="stationDialogTitle" width="680px" destroy-on-close>
      <el-empty v-if="!enabledStations.length" description="还没有配置工位 IP" :image-size="60">
        <el-button type="primary" @click="gotoConfig">去配置管理添加工位</el-button>
      </el-empty>
      <template v-else>
        <div class="station-tip">
          工位 IP 在「配置管理 → 工位 IP 配置」中维护，创建后按固定 IP 下发任务。
        </div>
        <el-checkbox-group v-model="selectedStations" class="station-list">
          <el-checkbox v-for="s in enabledStations" :key="s.no" :label="s.no">
            {{ s.name }}（{{ s.ip }}）
          </el-checkbox>
        </el-checkbox-group>
        <div class="station-actions">
          <el-button size="small" text @click="selectAllStations">全选</el-button>
          <el-button size="small" text @click="selectedStations = []">清空</el-button>
          <span class="hint">已选 {{ selectedStations.length }} 个工位</span>
        </div>
        <el-form v-if="testKind === 'aging'" :inline="true" label-width="100px" style="margin-top: 12px">
          <el-form-item :label="isCv84Aging ? '老化时长' : '老化轮数'">
            <el-input-number v-model="agingValue" :min="1" :max="isCv84Aging ? 9999 : 99999" />
            <span class="hint" style="margin-left: 6px">{{ isCv84Aging ? '小时' : '轮' }}</span>
          </el-form-item>
          <el-form-item v-if="!isCv84Aging" label="重启次数">
            <el-input-number v-model="agingReboot" :min="0" :max="9999" />
          </el-form-item>
        </el-form>
        <el-alert v-if="testKind === 'production'" type="warning" :closable="false" show-icon
                  style="margin-top: 12px"
                  title="生产测试会占用 SN/MAC 号池，并按工位持续循环，直到手动停止或号池用完。" />
        <el-form v-if="testKind === 'interface'" style="margin-top: 12px">
          <el-form-item>
            <el-checkbox v-model="interfaceLoop">循环任务（按工位）</el-checkbox>
            <span class="hint" style="margin-left: 8px">
              每个工位持续读取 DEVICE_SN，换板后自动执行下一轮接口测试
            </span>
          </el-form-item>
        </el-form>
      </template>
      <template #footer>
        <el-button @click="stationDialog = false">取消</el-button>
        <el-button type="primary" :loading="creating"
                   :disabled="!enabledStations.length || !selectedStations.length"
                   @click="createTasks">
          创建 {{ selectedStations.length }} 个任务
        </el-button>
      </template>
    </el-dialog>

    <!-- 老化设备发现 -->
    <el-dialog v-model="agingDiscoverVisible" title="老化设备发现" width="920px" destroy-on-close>
      <el-descriptions :column="3" border size="small">
        <el-descriptions-item label="产测码">{{ order?.test_code || codeInput }}</el-descriptions-item>
        <el-descriptions-item label="工单号">{{ order?.wo_no || '-' }}</el-descriptions-item>
        <el-descriptions-item label="期望 Device SN">{{ agingScan?.expected ?? snRows.length }}</el-descriptions-item>
      </el-descriptions>
      <el-form :inline="true" label-width="100px" style="margin-top: 12px">
        <el-form-item :label="isCv84Aging ? '老化时长' : '老化轮数'">
          <el-input-number v-model="agingValue" :min="1" :max="isCv84Aging ? 9999 : 99999" />
          <span class="hint" style="margin-left: 6px">{{ isCv84Aging ? '小时' : '轮' }}</span>
        </el-form-item>
        <el-form-item v-if="!isCv84Aging" label="重启次数">
          <el-input-number v-model="agingReboot" :min="0" :max="9999" />
        </el-form-item>
      </el-form>
      <el-form :inline="true" size="small" style="margin-top: 8px">
        <el-form-item label="扫描范围">
          <el-input v-model="agingRangeStart" placeholder="起始 IP，如 10.80.40.1"
                    style="width: 170px" />
          <span style="margin: 0 6px">~</span>
          <el-input v-model="agingRangeEnd" placeholder="结束 IP，如 10.80.40.254"
                    style="width: 170px" />
          <span class="hint" style="margin-left: 8px">留空则扫描 eth0 所在网段</span>
        </el-form-item>
      </el-form>
      <div class="station-actions">
        <el-button type="primary" :loading="agingDiscovering" @click="scanAgingDevices">
          扫描网段
        </el-button>
        <span class="hint" v-if="agingScan">
          网段 {{ agingScan.subnet || '-' }} · 扫描 {{ agingScan.scanned }} ·
          在线 {{ agingScan.alive }} · 匹配 {{ agingScan.matched?.length || 0 }} ·
          缺失 {{ agingScan.missing?.length || 0 }}
        </span>
      </div>
      <el-table v-if="agingScan" :data="agingDiscoverRows" size="small" height="320"
                style="margin-top: 12px" empty-text="没有在线设备">
        <el-table-column label="选择" width="60">
          <template #default="{ row }">
            <el-checkbox :model-value="agingSelected.includes(row.ip)"
                         :disabled="!row.matched"
                         @change="toggleAgingIp(row.ip, $event)" />
          </template>
        </el-table-column>
        <el-table-column prop="ip" label="IP" width="130" />
        <el-table-column prop="device_sn" label="Device SN" min-width="170" />
        <el-table-column prop="sn" label="SN" min-width="160" />
        <el-table-column prop="mac0" label="MAC0" min-width="140" />
        <el-table-column prop="module_type" label="型号" min-width="140" />
        <el-table-column label="状态" width="120">
          <template #default="{ row }">
            <el-tag size="small" :type="row.matched ? 'success' : 'danger'">
              {{ row.matched ? '匹配' : '未匹配' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="reason" label="说明" min-width="180" show-overflow-tooltip />
      </el-table>
      <el-alert v-if="agingScan?.missing?.length" type="warning" :closable="false"
                show-icon style="margin-top: 10px"
                :title="`缺失 Device SN：${agingScan.missing.join('、')}`" />
      <template #footer>
        <el-button @click="agingDiscoverVisible = false">取消</el-button>
        <el-button type="primary" :loading="agingCreating"
                   :disabled="agingDiscovering || !agingSelected.length"
                   @click="createAgingTasks">
          创建 {{ agingSelected.length }} 个老化任务
        </el-button>
      </template>
    </el-dialog>

    <!-- 创建结果 -->
    <el-card v-if="createdInfo" shadow="never" class="section-card">
      <template #header><span>创建结果</span></template>
      <el-alert :title="createdInfo.message" :type="createdInfo.ok ? 'success' : 'warning'"
                :closable="false" />
      <div v-if="createdInfo.detail" class="hint" style="margin-top: 8px">{{ createdInfo.detail }}</div>
      <div style="margin-top: 12px">
        <el-button size="small" type="primary" @click="gotoTarget">查看{{ kindLabel }}任务</el-button>
      </div>
    </el-card>
  </div>
</template>

<script setup lang="ts">
defineOptions({ name: 'IdhWorkOrderView' })
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import http from '@/api/http'
import LogViewer from '@/components/LogViewer.vue'
import { useProductLine } from '@/stores/productLine'

type TestKind = 'production' | 'interface' | 'aging'

const router = useRouter()
const { current, switchTo } = useProductLine()

const codeInput = ref('')
const loading = ref(false)
const order = ref<any>(null)
const importInfo = ref<any>(null)

const typeDialog = ref(false)
const stationDialog = ref(false)
const agingDiscoverVisible = ref(false)
const agingDiscovering = ref(false)
const agingCreating = ref(false)
const agingScan = ref<any>(null)
const agingRangeStart = ref('10.80.40.1')
const agingRangeEnd = ref('10.80.40.254')
const agingSelected = ref<string[]>([])
const testKind = ref<TestKind>('production')
const stations = ref<any[]>([])
const selectedStations = ref<number[]>([])
const creating = ref(false)
const agingValue = ref(24)
const agingReboot = ref(0)
const interfaceLoop = ref(true)
const prodCfg = ref<any>({})
const createdInfo = ref<any>(null)
const filling = ref(false)
const history = ref<any[]>([])
const historyLoading = ref(false)
const detailVisible = ref(false)
const detailData = ref<any>(null)

// 工单详情里的「进行中任务进展」：产测循环 + 接口循环按产测码匹配，
// 2s 轮询当前步骤 / 测试项进度 / 实时日志（增量），避免详情页只看到历史快照。
const liveTasks = ref<any[]>([])
const liveDetail = ref<any>(null)
const liveLogs = ref<any[]>([])
let liveTimer: any = null
let liveSeq = 0
let liveTestId = ''

const enabledStations = computed(() => stations.value.filter((s: any) => s.enabled))
const oem = computed<any>(() => order.value?.oem_config || {})
const snRows = computed(() => {
  const items = order.value?.items
  if (Array.isArray(items) && items.length) return items
  return (order.value?.sn_list || []).map((sn: string) => ({ sn }))
})
// SE13 工单只下发 Device SN，SN/MAC 由设备回读；未回读前不拿 Device SN 冒充 SN
const snRowsFromDevice = computed(() =>
  snRows.value.some((row: any) => row?.sn_from_device))
function snText(row: any) {
  return row?.sn || (row?.sn_from_device ? '设备回读' : '-')
}
function macText(row: any, key: 'mac0' | 'mac1') {
  return row?.[key] || (row?.sn_from_device ? '设备回读' : '-')
}
const kindLabel = computed(() => ({ production: '生产测试', interface: '接口测试', aging: '老化测试' }[testKind.value]))
const stationDialogTitle = computed(() => `选择${kindLabel.value}工位`)
const isCv84Aging = computed(() => {
  const text = `${oem.value.chip || ''} ${oem.value.product || ''} ${order.value?.product_model || ''}`.toUpperCase()
  return text.includes('CV84') || text.includes('SM13') || text.includes('SE13')
})
const targetPath = computed(() => {
  if (testKind.value === 'interface' && inferLine() === 'SM13') {
    return { path: '/production', query: { tab: 'interface' } }
  }
  return {
    production: '/production', interface: '/interface-test', aging: '/cluster-aging',
  }[testKind.value]
})

const agingDiscoverRows = computed(() => {
  const scan = agingScan.value
  if (!scan) return []
  return [
    ...(scan.matched || []).map((r: any) => ({ ...r, matched: true, reason: '' })),
    ...(scan.unmatched || []).map((r: any) => ({ ...r, matched: false })),
  ]
})

function errMsg(e: any, fallback: string) {
  const d = e?.response?.data?.detail
  if (typeof d === 'string' && d) return d
  if (d?.message) return d.message
  return e?.message || fallback
}

async function loadProdConfig() {
  try { prodCfg.value = await http.get('/production/config', { silent: true } as any) }
  catch { prodCfg.value = {} }
}

const profiles = ref<any[]>([])
async function loadProfiles() {
  try {
    const r: any = await http.get('/config/profiles', { silent: true } as any)
    profiles.value = r?.profiles || []
  } catch { profiles.value = [] }
}

// 工位循环任务按产品线取默认值（接口测试类型/DTS/型号）
const BATCH_LINE_DEFAULTS: Record<string, any> = {
  SM13: { test_type: 'sm13_interface_test', product_type: '0x16',
          module_type: 'S64-N3-83-10', dts_type: 'cv84x6_sm13v1_32G',
          restore_dts: 'cv84x6_sm13v1_32G', product: 'SM13', chip: 'CV84X6' },
  SE13: { test_type: 'se13_interface_test', product_type: '0x01',
          module_type: 'S64-A0-A3-10', dts_type: 'cv84x6_se13v1_32G',
          restore_dts: '', product: 'SE13', chip: 'CV84X6' },
}
function batchLine(): 'SM13' | 'SE13' {
  const raw = String(oem.value.product || poolLine() || 'SM13').toUpperCase()
  return raw.includes('SE13') ? 'SE13' : 'SM13'
}

// 接口测试的 profile 必须跟工单产品型号匹配（SE13 工单不能用 SM13 的模板）
function profileForOrder(): string {
  const model = String(oem.value.product || order.value?.product_model || '').toUpperCase()
  const key = model.split('(')[0].trim()
  if (key) {
    const hit = profiles.value.find((p: any) =>
      String(p?.name || '').toUpperCase().includes(key))
    if (hit?.name) return hit.name
  }
  return prodCfg.value?.test?.profile || ''
}

async function loadStations() {
  try {
    const r: any = await http.get('/production/stations', { silent: true } as any)
    stations.value = r?.stations || []
  } catch { stations.value = [] }
}

async function loadHistory() {
  historyLoading.value = true
  try {
    const r: any = await http.get('/idh/work-orders', { silent: true } as any)
    history.value = r?.items || []
  } catch {
    history.value = []
  } finally {
    historyLoading.value = false
  }
}

async function openDetail(code: string) {
  const c = (code || '').trim().toUpperCase()
  if (!c) { ElMessage.warning('缺少产测码'); return }
  detailData.value = null
  liveTasks.value = []
  liveDetail.value = null
  liveLogs.value = []
  liveSeq = 0
  liveTestId = ''
  detailVisible.value = true
  try {
    const r: any = await http.get(`/idh/work-orders/${encodeURIComponent(c)}`,
      { silent: true } as any)
    detailData.value = r?.data || null
    await refreshLive()
    startLive()
  } catch (e: any) {
    ElMessage.error(errMsg(e, '加载工单结果失败'))
    detailVisible.value = false
  }
}

function stopLive() {
  if (liveTimer) { clearInterval(liveTimer); liveTimer = null }
}

function startLive() {
  stopLive()
  liveTimer = setInterval(() => { refreshLive().catch(() => {}) }, 2000)
}

// 运行中的产测/接口循环任务：按产测码匹配，读取当前步骤与测试项进度
async function refreshLive() {
  const code = String(detailData.value?.test_code || codeInput.value || '').toUpperCase()
  if (!code) return
  const rows: any[] = []
  try {
    const p: any = await http.get('/production/loop/tasks', { silent: true } as any)
    for (const t of (p?.items || [])) {
      if (String(t.test_code || '').toUpperCase() !== code) continue
      if (!['running', 'pausing', 'paused', 'interrupted', 'waiting_sn'].includes(String(t.status))) continue
      rows.push({ ...t, _kind: 'production' })
    }
  } catch { /* 忽略 */ }
  try {
    const i: any = await http.get('/interface/loop/tasks', { silent: true } as any)
    for (const t of (i?.items || [])) {
      if (String(t.test_code || '').toUpperCase() !== code) continue
      if (!['running', 'pausing', 'paused'].includes(String(t.status))) continue
      rows.push({ ...t, _kind: 'interface' })
    }
  } catch { /* 忽略 */ }
  liveTasks.value = rows
  // 刷新当前选中的进展详情
  if (liveDetail.value?.taskId) {
    const still = rows.find((r: any) => r.id === liveDetail.value.taskId)
    if (still) await loadLiveDetail(still)
    else liveDetail.value = null
  }
}

async function loadLiveDetail(row: any) {
  const testId = String(row.current_test_id || '')
  let testInfo: any = null
  if (testId) {
    try {
      testInfo = await http.get(`/tests/${testId}`, { silent: true } as any)
    } catch {
      testInfo = null
    }
  }
  const steps = (testInfo?.all_steps?.length ? testInfo.all_steps : (testInfo?.steps || []))
    .slice().sort((a: any, b: any) => (a.step_index ?? 0) - (b.step_index ?? 0))
  const done = steps.filter((s: any) => !['pending', 'running'].includes(String(s.result || ''))).length
  liveDetail.value = {
    taskId: row.id,
    title: `${row.name || row.station_ip}（${row._kind === 'production' ? '产测循环' : '接口循环'}）`,
    current_step: testInfo?.current_step_label || testInfo?.current_step_name
      || row.current_step || row.test_step || '-',
    upload: testInfo?.progress?.upload_test_files || testInfo?.progress?.upload || null,
    steps,
    done,
    total: steps.length,
    passed: steps.filter((s: any) => s.result === 'pass').length,
    failed: steps.filter((s: any) => s.result === 'fail').length,
  }
  // 同一任务内测试项实时刷新，但不重置已滚动日志
  await fetchLiveLogs(testId)
}

async function showLiveLogs(row: any) {
  liveLogs.value = []
  liveSeq = 0
  liveTestId = ''
  await loadLiveDetail(row)
}

async function fetchLiveLogs(testId: string) {
  if (!testId) return
  if (testId !== liveTestId) {
    liveTestId = testId
    liveSeq = 0
    liveLogs.value = []
  }
  try {
    const res: any = await http.get(`/tests/${testId}/logs`,
      { params: { after_seq: liveSeq, limit: 200 }, silent: true } as any)
    const entries = res?.logs || []
    if (!entries.length) return
    const next = liveLogs.value.slice()
    const keys = new Set(next.map((x: any) => `${x.timestamp}|${x.source}|${x.message}`))
    for (const e of entries) {
      const seq = Number(e.seq || 0)
      if (seq > liveSeq) liveSeq = seq
      const key = `${e.timestamp}|${e.source}|${e.message}`
      if (keys.has(key)) continue
      keys.add(key)
      next.push({ timestamp: e.timestamp || '', level: e.level || 'INFO',
                  source: e.source || '', message: e.message || '' })
    }
    liveLogs.value = next.slice(-600)
  } catch { /* 测试对象被清理时保留已有日志 */ }
}

function liveResultText(result: string) {
  const map: Record<string, string> = {
    pass: '通过', fail: '失败', skip: '跳过', running: '进行中', pending: '等待',
  }
  return map[String(result || '')] || (result || '-')
}

function livePhaseText(p: any) {
  const map: Record<string, string> = {
    prepare: '创建设备目录', pack: '打包', transfer: '传输',
    extract: '解压', verify: 'MD5 校验', done: '完成', error: '失败',
  }
  const phase = map[String(p?.phase || '')] || p?.phase || ''
  return p?.detail ? `${phase}：${p.detail}` : phase
}

async function loadSavedOrder(code: string) {
  try {
    const r: any = await http.get(`/idh/work-orders/${encodeURIComponent(code)}`,
      { silent: true } as any)
    const d = r?.data || {}
    if (!d.order) throw new Error('工单快照为空')
    order.value = d.order
    codeInput.value = d.test_code || code
    importInfo.value = null
    createdInfo.value = null
    ElMessage.success(`已载入工单 ${d.wo_no || d.test_code}`)
  } catch (e: any) {
    ElMessage.error(errMsg(e, '载入工单失败'))
  }
}

function tagType(state: string) {
  if (state === 'PASS') return 'success'
  if (state === 'FAIL') return 'danger'
  if (state === 'RUNNING') return 'warning'
  return 'info'
}

function resetSelection() {
  selectedStations.value = enabledStations.value.map((s: any) => s.no)
}

function selectAllStations() { resetSelection() }

async function fetchOrder() {
  const code = (codeInput.value || '').trim().toUpperCase()
  if (!code) { ElMessage.warning('请输入产测码'); return }
  loading.value = true
  order.value = null
  importInfo.value = null
  createdInfo.value = null
  try {
    const res: any = await http.post('/idh/work-order', { test_code: code },
      { timeout: 30000, silent: true } as any)
    order.value = res.data
    ElMessage.success(`工单 ${res.data.wo_no || '-'}，待测 ${res.data.sn_count ?? 0} 个 SN`)
    await loadHistory()

    // 自动导入本工单待测 SN/MAC 到本机号池，生产测试建任务时直接取号
    if ((res.data.sn_count ?? 0) > 0) {
      try {
        const imp: any = await http.post('/idh/import',
          { wo_no: res.data.wo_no || '', test_code: code, line: poolLine() },
          { timeout: 60000, silent: true } as any)
        importInfo.value = imp.data || {}
      } catch (e: any) {
        ElMessage.warning(`SN 导入失败：${errMsg(e, '未知错误')}，仍可查看工单`)
      }
    }
    typeDialog.value = true
  } catch (e: any) {
    ElMessage.error(errMsg(e, '获取工单失败'))
  } finally {
    loading.value = false
  }
}

function chooseKind(kind: TestKind) {
  testKind.value = kind
  typeDialog.value = false
  resetSelection()
  if (kind === 'aging') {
    agingScan.value = null
    agingSelected.value = []
    agingDiscoverVisible.value = true
    return
  }
  if (!enabledStations.value.length) {
    ElMessage.warning('请先在配置管理中添加工位 IP')
  }
  stationDialog.value = true
}

function toggleAgingIp(ip: string, checked: boolean) {
  if (checked) {
    if (!agingSelected.value.includes(ip)) agingSelected.value.push(ip)
  } else {
    agingSelected.value = agingSelected.value.filter((x) => x !== ip)
  }
}

async function scanAgingDevices() {
  const code = order.value?.test_code || codeInput.value
  if (!code) { ElMessage.warning('请先获取工单'); return }
  agingDiscovering.value = true
  agingScan.value = null
  agingSelected.value = []
  try {
    const r: any = await http.post('/idh/aging/discover', {
      test_code: code,
      wo_no: order.value?.wo_no || '',
      interface: 'eth0',
      timeout: 2,
      start_ip: agingRangeStart.value.trim(),
      end_ip: agingRangeEnd.value.trim(),
    }, { timeout: 120000 } as any)
    agingScan.value = r?.data || r
    agingSelected.value = (agingScan.value?.matched || []).map((x: any) => x.ip)
    if (!agingScan.value?.matched?.length) {
      ElMessage.warning('没有匹配到本工单的设备')
    } else {
      ElMessage.success(`匹配 ${agingScan.value.matched.length} 台设备`)
    }
  } catch (e: any) {
    ElMessage.error(errMsg(e, '扫描失败'))
  } finally {
    agingDiscovering.value = false
  }
}

async function createAgingTasks() {
  if (!agingSelected.value.length) return
  const code = order.value?.test_code || codeInput.value
  const rows = agingDiscoverRows.value.filter(
    (r: any) => r.matched && agingSelected.value.includes(r.ip))
  if (!rows.length) return
  agingCreating.value = true
  createdInfo.value = null
  try {
    const line = inferLine()
    switchTo(line)
    const devices = rows.map((r: any) => ({
      ip: r.ip,
      params: {
        ...(isCv84Aging.value
          ? { aging_time: agingValue.value * 3600, chip_model: 'cv84x6' }
          : { loop: agingValue.value, reboot: agingReboot.value, chip_model: 'bm1688' }),
        wo_no: order.value?.wo_no || '',
        test_code: code,
        // 老化列表显示 + 重传时按 SN 重新定位 IP
        sn: r.sn || '',
        device_sn: r.device_sn || '',
        scan_start_ip: agingRangeStart.value.trim(),
        scan_end_ip: agingRangeEnd.value.trim(),
      },
    }))
    const res: any = await http.post('/tests/cluster', {
      test_type: testTypeFor('aging'),
      product_model: oem.value.product || order.value?.product_model || '',
      devices,
      write_oem: false,
      oem_profile: prodCfg.value?.test?.profile || null,
    }, { timeout: 60000 } as any)
    await http.post(`/tests/cluster/${res.cluster_id}/start`, {},
      { timeout: 60000 } as any)
    createdInfo.value = {
      ok: true,
      message: `已创建 ${rows.length} 个老化任务`,
      detail: `集群 ${res.cluster_id}，设备：${rows.map((r: any) => r.ip).join('、')}`,
    }
    ElMessage.success(createdInfo.value.message)
    agingDiscoverVisible.value = false
    router.push('/cluster-aging')
  } catch (e: any) {
    ElMessage.error(errMsg(e, '创建老化任务失败'))
  } finally {
    agingCreating.value = false
  }
}

function gotoConfig() {
  stationDialog.value = false
  router.push('/config')
}

function gotoTarget() {
  router.push(targetPath.value)
}

// 弹窗关闭时停止实时进展轮询，避免后台持续请求
watch(detailVisible, (visible) => {
  if (!visible) stopLive()
})

// 按 OEM 产品/芯片推断产品线，避免在 SM13 工单下用 Athena2 的测试类型
function inferLine(): 'SM13' | 'X2' | 'Athena2' {
  const text = `${oem.value.product || ''} ${order.value?.product_model || ''} ${oem.value.chip || ''}`.toUpperCase()
  if (text.includes('SM13') || text.includes('S64-N3')) return 'SM13'
  if (text.includes('SE13') || text.includes('CV84')) return 'X2'
  return current.value
}

// 号池产品线：优先用 OEM 下发的 product（与生产任务 line 保持一致）
function poolLine(): string {
  return oem.value.product || ({
    SM13: 'SM13', X2: 'SE13', Athena2: 'SE9',
  }[inferLine()])
}

function testTypeFor(kind: 'interface' | 'aging'): string {
  const line = inferLine()
  if (kind === 'aging') {
    return line === 'SM13' ? 'sm13_aging_test' : line === 'X2' ? 'se13_aging_test' : 'se9_aging_test'
  }
  return line === 'SM13' ? 'sm13_interface_test' : line === 'X2' ? 'se13_interface_test' : 'se9_interface_test'
}

// IDH 3.0.1：创建/复用 IDH 测试任务，拿到工单标识和配置快照
async function ensureIdhTask(): Promise<any> {
  const code = order.value?.test_code || codeInput.value
  try {
    const t: any = await http.post('/idh/task', { test_code: code },
      { timeout: 30000, silent: true } as any)
    const snap = t?.data || {}
    order.value = { ...order.value, ...snap }
    return snap
  } catch (e: any) {
    ElMessage.warning(`IDH 创建测试任务失败，使用当前工单信息：${errMsg(e, '未知错误')}`)
    return order.value || {}
  }
}

function selectedStationRows() {
  const nos = new Set(selectedStations.value)
  return stations.value.filter((s: any) => s.enabled && nos.has(s.no))
}

async function createTasks() {
  if (!order.value) { ElMessage.warning('请先获取工单'); return }
  const rows = selectedStationRows()
  if (!rows.length) { ElMessage.warning('请选择至少一个工位'); return }
  creating.value = true
  createdInfo.value = null
  try {
    const line = inferLine()
    switchTo(line)
    const code = order.value.test_code || codeInput.value

    if (testKind.value === 'production') {
      const snap = await ensureIdhTask()
      const line = batchLine()
      const defs = BATCH_LINE_DEFAULTS[line]
      const body: any = {
        station_nos: rows.map((s: any) => s.no),
        wo_no: snap.wo_no || order.value.wo_no || '',
        wo_id: snap.wo_id || order.value.wo_id || '',
        test_code: snap.test_code || code,
        idh_task_no: snap.task_no || '',
        idh_task_id: snap.task_id || '',
        test_options: snap.test_options || order.value.test_options || {},
        line,
        product_type: oem.value.product_type || defs.product_type,
        module_type: oem.value.module_type || defs.module_type,
        dts_type: oem.value.dts_type || defs.dts_type,
        restore_dts: line === 'SE13' ? '' : (oem.value.dts_type || defs.restore_dts),
        product: oem.value.product || defs.product,
        chip: oem.value.chip || defs.chip,
        hw_version: oem.value.hw_version || 'V1.0',
        firmware: prodCfg.value?.firmware?.file || '',
        profile: profileForOrder() || prodCfg.value?.test?.profile || '',
        test_type: line === 'SE13' ? 'se13_interface_test'
          : (prodCfg.value?.test?.test_type || defs.test_type),
      }
      const r: any = await http.post('/production/loop/tasks/batch', body, { timeout: 60000 } as any)
      const d = r?.data || {}
      const items = d.items || []
      const errors = d.errors || []
      createdInfo.value = {
        ok: errors.length === 0,
        message: `已创建 ${items.length} 个生产测试任务${errors.length ? `，失败 ${errors.length} 个` : ''}`,
        detail: errors.map((e: any) => `工位${e.station_no}：${e.error}`).join('；'),
      }
      if (errors.length) ElMessage.warning(createdInfo.value.message)
      else ElMessage.success(createdInfo.value.message)
      stationDialog.value = false
      if (items.length) router.push('/production')
      return
    }

    const snap = testKind.value === 'interface' ? await ensureIdhTask() : (order.value || {})
    if (testKind.value === 'interface' && interfaceLoop.value) {
      const body: any = {
        station_nos: rows.map((s: any) => s.no),
        test_code: snap.test_code || code,
        wo_no: snap.wo_no || order.value.wo_no || '',
        test_type: testTypeFor('interface'),
        product_model: oem.value.product || order.value.product_model || '',
        profile: profileForOrder(),
        test_options: snap.test_options || order.value.test_options || {},
      }
      const r: any = await http.post('/interface/loop/tasks/batch', body,
        { timeout: 60000 } as any)
      const d = r?.data || r || {}
      const items = d.items || []
      const errors = d.errors || []
      createdInfo.value = {
        ok: errors.length === 0,
        message: `已创建 ${items.length} 个接口循环任务${errors.length ? `，失败 ${errors.length} 个` : ''}；可在接口测试页点「详情」查看 case 进展`,
        detail: errors.map((e: any) => `工位${e.station_no}：${e.error}`).join('；'),
      }
      if (errors.length) ElMessage.warning(createdInfo.value.message)
      else ElMessage.success(createdInfo.value.message)
      stationDialog.value = false
      if (items.length) router.push(targetPath.value)
      return
    }
    const devices = rows.map((s: any) => ({
      ip: s.ip,
      params: testKind.value === 'aging'
        ? (isCv84Aging.value
            ? { aging_time: agingValue.value * 3600, chip_model: 'cv84x6',
                wo_no: snap.wo_no || order.value.wo_no || '', test_code: code }
            : { loop: agingValue.value, reboot: agingReboot.value, chip_model: 'bm1688',
                wo_no: snap.wo_no || order.value.wo_no || '', test_code: code })
        : {
            wo_no: snap.wo_no || order.value.wo_no || '',
            test_code: code,
            profile: profileForOrder(),
            test_options: snap.test_options || order.value.test_options || {},
            source: 'idh',
          },
    }))
    const res: any = await http.post('/tests/cluster', {
      test_type: testTypeFor(testKind.value === 'aging' ? 'aging' : 'interface'),
      product_model: oem.value.product || order.value.product_model || '',
      devices,
      write_oem: false,
      oem_profile: prodCfg.value?.test?.profile || null,
    }, { timeout: 60000 } as any)
    await http.post(`/tests/cluster/${res.cluster_id}/start`, {}, { timeout: 60000 } as any)
    createdInfo.value = {
      ok: true,
      message: `已创建 ${rows.length} 个${kindLabel.value}任务`,
      detail: `集群 ${res.cluster_id}，工位：${rows.map((s: any) => `${s.name}(${s.ip})`).join('、')}`,
    }
    ElMessage.success(createdInfo.value.message)
    stationDialog.value = false
    router.push(targetPath.value)
  } catch (e: any) {
    const msg = errMsg(e, '创建任务失败')
    createdInfo.value = { ok: false, message: msg, detail: '' }
    ElMessage.error(msg)
  } finally {
    creating.value = false
  }
}

async function fillResults() {
  if (!order.value) return
  filling.value = true
  try {
    const res: any = await http.post('/idh/fill', {
      wo_no: order.value.wo_no || '',
      test_code: order.value.test_code || codeInput.value,
    }, { timeout: 60000, silent: true } as any)
    const n = res?.data?.updated ?? 0
    ElMessage.success(`已回填 ${n} 个 SN 测试结果`)
  } catch (e: any) {
    ElMessage.error(errMsg(e, '回填失败'))
  } finally {
    filling.value = false
  }
}

function copySns() {
  const text = snRows.value
    .map((row: any) => row?.sn || row?.device_sn || '')
    .filter(Boolean)
    .join('\n')
  if (!text) return
  navigator.clipboard?.writeText(text).then(
    () => ElMessage.success('SN 列表已复制'),
    () => ElMessage.warning('复制失败，请手动选择'),
  )
}

onMounted(() => {
  loadStations()
  loadProdConfig()
  loadProfiles()
  loadHistory()
})

onBeforeUnmount(() => {
  stopLive()
})
</script>

<style scoped>
.idh-view { max-width: 1400px; margin: 0 auto; }
.page-title { font-size: 24px; margin-bottom: 16px; }
.section-card { margin-bottom: 16px; background-color: var(--bg-card); border-color: var(--border-color); }
.card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.head-actions { display: flex; align-items: center; gap: 8px; }
.hint { font-size: 12px; color: var(--text-secondary); }
.opts { margin: 12px 0 4px; display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.opts-title { font-size: 13px; color: var(--text-secondary); }
.opt-tag { margin-right: 4px; }
.sn-head { display: flex; align-items: center; justify-content: space-between; margin: 14px 0 8px; font-weight: 600; }
.type-list { display: flex; flex-direction: column; gap: 10px; }
.type-option { border: 1px solid var(--border-color); border-radius: 8px; padding: 14px 16px; cursor: pointer; transition: all .15s; }
.type-option:hover { border-color: var(--accent); background-color: var(--bg-secondary); }
.type-name { font-size: 16px; font-weight: 600; margin-bottom: 4px; }
.type-desc { font-size: 13px; color: var(--text-secondary); }
.station-tip { font-size: 12px; color: var(--text-secondary); margin-bottom: 10px; }
.station-list { display: flex; flex-wrap: wrap; gap: 8px 18px; }
.station-actions { display: flex; align-items: center; gap: 10px; margin-top: 10px; }
.res-time { font-size: 11px; color: var(--text-secondary); margin-top: 2px; }
.res-fail { font-size: 11px; color: var(--danger, #f56c6c); margin-top: 2px; word-break: break-all; }
</style>
