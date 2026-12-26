import { createRouter, createWebHashHistory } from 'vue-router'
import { useProductLine } from '@/stores/productLine'

const router = createRouter({
  history: createWebHashHistory(),
  routes: [
    {
      path: '/',
      redirect: '/cluster-aging',
    },
    {
      path: '/test-config/:type',
      name: 'test-config',
      component: () => import('@/views/TestConfigView.vue'),
      meta: { title: '测试配置' },
    },
    {
      path: '/test-run/:id',
      name: 'test-run',
      component: () => import('@/views/TestRunView.vue'),
      meta: { title: '测试执行' },
    },
    {
      path: '/results',
      name: 'results',
      component: () => import('@/views/TestResultsView.vue'),
      meta: { title: '测试结果' },
    },
    {
      path: '/sn-captures',
      name: 'sn-captures',
      component: () => import('@/views/SnCaptureView.vue'),
      meta: { title: '外观检测' },
    },
    {
      path: '/camera-preview',
      name: 'camera-preview',
      component: () => import('@/views/CameraPreviewView.vue'),
      meta: { title: '调机预览' },
    },
    {
      path: '/devices',
      name: 'devices',
      component: () => import('@/views/DeviceManageView.vue'),
      meta: { title: '设备管理' },
    },
    {
      path: '/oem',
      name: 'oem',
      component: () => import('@/views/OemPoolView.vue'),
      meta: { title: 'OEM 数据' },
    },
    {
      path: '/idh',
      name: 'idh',
      component: () => import('@/views/IdhWorkOrderView.vue'),
      meta: { title: '工单任务' },
    },
    {
      path: '/config',
      name: 'config',
      component: () => import('@/views/ConfigManageView.vue'),
      meta: { title: '配置管理' },
    },
    {
      path: '/firmware',
      name: 'firmware',
      component: () => import('@/views/FirmwareManageView.vue'),
      meta: { title: '固件版本' },
    },
    {
      path: '/production',
      name: 'production',
      component: () => import('@/views/Sm13TestView.vue'),
      meta: { title: '生产测试' },
      // SM13 只有一个合并页面：产测循环（自动 TFTP 刷机 + OEM + 接口测试 + 回填）
      // + 同页可展开的「手动接口测试（不刷机）」；不再拆成两个入口。
      beforeEnter: () => (useProductLine().current.value === 'SM13' ? true : '/interface-test'),
    },
    {
      path: '/cluster-aging',
      name: 'cluster-aging',
      component: () => import('@/views/ClusterAgingView.vue'),
      meta: { title: '老化测试' },
    },
    {
      path: '/interface-test',
      name: 'interface-test',
      component: () => import('@/views/InterfaceTestView.vue'),
      meta: { title: '接口测试' },
      // SM13 主入口就是本页（接口循环/产测码 + 手动接口测试同页），
      // 不再重定向到 /production（产测循环只是高级入口）。
    },
    {
      // 手动接口测试（不刷机）：SM13 也允许直达，用于已刷机单板复测
      path: '/interface-manual',
      name: 'interface-manual',
      component: () => import('@/views/InterfaceTestView.vue'),
      meta: { title: '手动接口测试' },
    },
    {
      path: '/product-model/new',
      name: 'product-model-new',
      component: () => import('@/views/ProductModelCreateView.vue'),
      meta: { title: '新建产品型号' },
    },
    {
      path: '/ai-report/:id',
      name: 'ai-report',
      component: () => import('@/views/AiReportView.vue'),
      meta: { title: 'AI 分析报告' },
    },
    {
      path: '/result-detail/:id',
      name: 'result-detail',
      component: () => import('@/views/ResultDetailView.vue'),
      meta: { title: '测试详情' },
    },
  ],
})

export default router
