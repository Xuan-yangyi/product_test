import { onUnmounted, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import http from '@/api/http'

interface Cluster {
  clusterId: string
  testType: string
  status: string
  nodes: any[]
  summary: { total: number; completed: number; failed: number; running: number }
  _resuming?: boolean
}

/** 共用集群列表。保留终态供人工查看，每个页面只维护一个刷新定时器。 */
export function useClusters(kind: 'aging' | 'interface') {
  const activeClusters = ref<Cluster[]>([])
  let timer: number | undefined
  let disposed = false
  let loading: Promise<void> | undefined
  const revisions = new Map<string, number>()
  const live = (c: Cluster) => c.status === 'running' || c.status === 'pending'

  function schedule() {
    if (disposed || timer !== undefined || !activeClusters.value.some(live)) return
    timer = window.setTimeout(async () => {
      await Promise.allSettled(activeClusters.value.filter(live).map(refreshSingleCluster))
      timer = undefined
      schedule()
    }, 5000)
  }

  async function refreshSingleCluster({ clusterId }: Pick<Cluster, 'clusterId'>) {
    const revision = (revisions.get(clusterId) ?? 0) + 1
    revisions.set(clusterId, revision)
    const data: any = await http.get(`/tests/cluster/${clusterId}`)
    if (disposed || revision !== revisions.get(clusterId)) return
    const cluster = {
      clusterId, testType: data.test_type, status: data.status,
      nodes: data.nodes || [], summary: data.summary,
    }
    const existing = activeClusters.value.find(c => c.clusterId === clusterId)
    if (existing) Object.assign(existing, cluster)
    else activeClusters.value.push(cluster)
    schedule()
    return cluster
  }

  async function load() {
    const response: any = await http.get('/tests/cluster')
    if (disposed) return
    const list = (response.clusters || []).filter((c: any) => c.test_type.endsWith('_' + kind + '_test'))
    await Promise.allSettled(list.map((c: any) => refreshSingleCluster({ clusterId: c.cluster_id })))
  }

  function loadExistingClusters() {
    // keep-alive 首次进入会同时触发 mounted 和 activated。
    if (!loading) loading = load().catch(() => {}).finally(() => { loading = undefined })
    return loading
  }

  async function dismissCluster(clusterId: string) {
    const cluster = activeClusters.value.find(c => c.clusterId === clusterId)
    if (!cluster || cluster.status === 'running') return
    if (cluster.status === 'interrupted' || cluster.status === 'pending') {
      try {
        await ElMessageBox.confirm('清除后将无法恢复此集群的监控，设备上的程序可能仍在运行。', '清除集群')
      } catch { return }
    }
    await http.delete(`/tests/cluster/${clusterId}`)
    revisions.delete(clusterId)
    activeClusters.value = activeClusters.value.filter(c => c.clusterId !== clusterId)
    ElMessage.success('已清除')
  }

  async function resumeCluster(clusterId: string) {
    const cluster = activeClusters.value.find(c => c.clusterId === clusterId)
    if (!cluster || cluster._resuming) return
    if (kind === 'interface') {
      try {
        await ElMessageBox.confirm('未结束的设备将按原配置重新执行接口测试，包括已启用的写入步骤。请核对设备。', '重新测试')
      } catch { return }
    }
    cluster._resuming = true
    try {
      await http.post(`/tests/cluster/${clusterId}/resume`)
      const current = await refreshSingleCluster(cluster)
      if (current?.status === 'failed') ElMessage.error('恢复失败，请查看节点详情')
      else ElMessage.success(kind === 'aging' ? '监控已恢复' : '接口测试已重新启动')
    } finally {
      cluster._resuming = false
    }
  }

  onUnmounted(() => {
    disposed = true
    window.clearTimeout(timer)
  })
  return { activeClusters, loadExistingClusters, refreshSingleCluster, dismissCluster, resumeCluster }
}
