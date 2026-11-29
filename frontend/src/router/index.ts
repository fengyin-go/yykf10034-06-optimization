import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import ScoreBatchView from '@/views/ScoreBatchView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 静态路由优先于下方动态 :moduleKey，承载成绩轮次批量确认与晋级办理。
    { path: '/score-batch', name: 'score-batch', component: ScoreBatchView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
