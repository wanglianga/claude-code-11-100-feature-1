import { createRouter, createWebHistory } from 'vue-router'
import { getToken, getUser, ROLE_HOME } from './lib/api'
import LoginView from './views/LoginView.vue'

const routes = [
  { path: '/login', name: 'login', component: LoginView, meta: { public: true } },
  { path: '/', redirect: () => ROLE_HOME[getUser()?.role] || '/requirements' },
  { path: '/requirements', name: 'requirements', component: () => import('./views/RequirementsView.vue'),
    meta: { title: '需求与排料' } },
  { path: '/requirements/:id', name: 'requirement', component: () => import('./views/RequirementDetailView.vue'),
    meta: { title: '需求详情' } },
  { path: '/picking', name: 'picking', component: () => import('./views/PickingView.vue'),
    meta: { title: '领料扫码' } },
  { path: '/cutting', name: 'cutting', component: () => import('./views/CuttingView.vue'),
    meta: { title: '分刀报工' } },
  { path: '/cutting/:id', name: 'job', component: () => import('./views/CutJobView.vue'),
    meta: { title: '锯切作业' } },
  { path: '/remnants', name: 'remnants', component: () => import('./views/RemnantsView.vue'),
    meta: { title: '余料验收' } },
  { path: '/handover', name: 'handover', component: () => import('./views/HandoverView.vue'),
    meta: { title: '项目签收' } },
  { path: '/inventory', name: 'inventory', component: () => import('./views/InventoryView.vue'),
    meta: { title: '物理库存' } },
  { path: '/simulator', name: 'simulator', component: () => import('./views/SimulatorView.vue'),
    meta: { title: '扫码/锯切模拟端' } },
  { path: '/walls', name: 'walls', component: () => import('./views/WallsView.vue'),
    meta: { title: '墙面铺装' } },
  { path: '/walls/:id', name: 'wall-design', component: () => import('./views/WallDesignView.vue'),
    meta: { title: '墙面绘制与排版' } },
  { path: '/walls/:id/approve', name: 'wall-approve', component: () => import('./views/WallApproveView.vue'),
    meta: { title: '批准加工' } },
  { path: '/walls/:id/install', name: 'wall-install', component: () => import('./views/WallInstallView.vue'),
    meta: { title: '按位交付与签收' } },
]

const router = createRouter({ history: createWebHistory(), routes })

router.beforeEach((to) => {
  if (to.meta.public) return true
  if (!getToken()) return { name: 'login', query: { next: to.fullPath } }
  return true
})

export default router
