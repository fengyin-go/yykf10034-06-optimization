<template>
  <section class="page" data-module="score-batch">
    <header class="page-head">
      <div>
        <h2>成绩批量确认（按轮次）</h2>
        <p class="page-desc">
          裁判按赛事与轮次圈定一轮成绩批量确认，回执逐条核对并关联实际比赛；
          有有效申诉的场次成绩冻结，不作为晋级依据，批次可中断续做且不重复入榜。
        </p>
      </div>
    </header>

    <!-- 第一步：圈定一轮 -->
    <form class="filter-bar" @submit.prevent="createBatch">
      <label class="filter-item">
        <span>关联赛事</span>
        <input v-model="eventName" data-testid="batch-event" placeholder="如：2026城市篮球联赛" />
      </label>
      <label class="filter-item">
        <span>轮次</span>
        <input v-model="roundName" data-testid="batch-round" placeholder="如：小组赛第1轮" />
      </label>
      <button class="btn primary" data-testid="batch-create" type="submit" :disabled="busy">
        {{ busy ? '提交中…' : '圈定本轮并生成回执' }}
      </button>
      <button class="btn ghost" type="button" @click="fillPreset('小组赛第1轮')">第1轮（甲+乙两场）</button>
      <button class="btn ghost" type="button" @click="fillPreset('小组赛第2轮')">第2轮</button>
    </form>

    <p v-if="message" class="flow-result" data-testid="batch-message">{{ message }}</p>

    <!-- 批次概要 + 操作 -->
    <div v-if="batch" class="batch-head">
      <div class="batch-meta">
        <strong>批次 #{{ batch.id }}</strong>
        <span>{{ batch.关联赛事 }} · {{ batch.轮次 }}</span>
        <span class="badge" :class="batch.abnormal ? 'badge-danger' : 'badge-ok'">
          {{ batch.批次状态 }}
        </span>
        <span class="muted">办理/重试次数：{{ batch.重试次数 }}</span>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="batch-process" type="button" :disabled="busy" @click="process">
          办理 / 重试本批
        </button>
        <button class="btn" data-testid="batch-reopen" type="button" :disabled="busy" @click="reopen">
          重开查看状态
        </button>
        <button class="btn" data-testid="batch-review" type="button" :disabled="busy" @click="review">
          读取回执做晋级校验
        </button>
        <button class="btn primary" data-testid="batch-confirm" type="button" :disabled="busy" @click="confirm">
          办理本轮晋级
        </button>
      </div>
    </div>

    <!-- 批次确认回执：逐条核对，关联实际比赛 -->
    <table v-if="batch" class="data-table" data-testid="receipt-table">
      <thead>
        <tr>
          <th>成绩id</th><th>赛程id</th><th>实际比赛（对阵）</th><th>队伍</th>
          <th>得分值</th><th>回执状态</th><th>关联申诉</th><th>是否已入榜</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="item in batch.回执条目" :key="String(item.成绩id)" :data-status="String(item.条目状态)">
          <td>{{ item.成绩id }}</td>
          <td>{{ item.赛程id }}</td>
          <td>{{ item.对阵双方 || '—' }}</td>
          <td>{{ item.队伍名称 }}</td>
          <td>{{ item.得分值 }}</td>
          <td><span class="badge" :class="badgeClass(item.条目状态)">{{ item.条目状态 }}</span></td>
          <td>{{ item.关联申诉?.length ? '申诉单 ' + item.关联申诉.join('、') : '—' }}</td>
          <td>{{ item.入榜标记 ? '是' : '否' }}</td>
        </tr>
      </tbody>
    </table>

    <!-- 晋级校验结果：分开可用分数与受申诉影响资格 -->
    <div v-if="reviewData" class="promotion-grid" data-testid="promotion-review">
      <article class="cross-card">
        <h4>可使用的分数（{{ reviewData.可用分数?.length ?? 0 }} 支队伍）</h4>
        <p v-for="u in reviewData.可用分数" :key="u.队伍名称">
          {{ u.队伍名称 }}：本轮可用 {{ u.可用分数 }} 分（已确认 {{ u.成绩条数 }} 条）
        </p>
        <p v-if="!reviewData.可用分数?.length" class="muted">本轮暂无可确认分数</p>
      </article>
      <article class="cross-card danger-card">
        <h4>仍受申诉影响的资格（{{ reviewData.受申诉影响资格?.length ?? 0 }} 支队伍）</h4>
        <p v-for="b in reviewData.受申诉影响资格" :key="b.队伍名称">
          {{ b.队伍名称 }}：{{ b.阻断原因 }}
          <span v-if="b.关联申诉?.length">（申诉单 {{ b.关联申诉.join('、') }}）</span>
        </p>
        <p v-if="!reviewData.受申诉影响资格?.length" class="muted">无受申诉冻结队伍</p>
      </article>
      <article class="cross-card">
        <h4>待处理资格（{{ reviewData.待处理资格?.length ?? 0 }} 支队伍）</h4>
        <p v-for="w in reviewData.待处理资格" :key="w.队伍名称">{{ w.队伍名称 }}：{{ w.阻断原因 }}</p>
        <p v-if="!reviewData.待处理资格?.length" class="muted">无遗留待处理</p>
      </article>
    </div>

    <!-- 晋级确认结果 -->
    <div v-if="confirmData" class="cross-panel" data-testid="promotion-confirm">
      <h4>晋级确认结果（{{ confirmData.轮次 }}）</h4>
      <p>已确认晋级：{{ confirmData.已确认晋级?.join('、') || '无' }}</p>
      <p v-for="r in confirmData.未确认队伍" :key="r" class="error-text">未写入：{{ r }}</p>
    </div>

    <footer class="page-foot">
      <span class="muted">每次办理仅作用于明确选中的一轮，同队伍其他轮次成绩保持不变。</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { ref } from 'vue'

import {
  confirmPromotion,
  createScoreBatch,
  processScoreBatch,
  reopenScoreBatch,
  reviewPromotion,
} from '@/api/backend-service'

const DEFAULT_EVENT = '2026城市篮球联赛'
const eventName = ref(DEFAULT_EVENT)
const roundName = ref('小组赛第1轮')
const busy = ref(false)
const message = ref('')
const batch = ref<Record<string, any> | null>(null)
const reviewData = ref<Record<string, any> | null>(null)
const confirmData = ref<Record<string, any> | null>(null)

function fillPreset(round: string) {
  eventName.value = DEFAULT_EVENT
  roundName.value = round
}

function badgeClass(status: string): string {
  if (status === '已确认' || status === '已确认跳过') return 'badge-ok'
  if (status === '申诉冻结') return 'badge-danger'
  return 'badge-warn'
}

async function run(task: () => Promise<any>, onData: (res: any) => void) {
  busy.value = true
  message.value = ''
  try {
    const res = await task()
    message.value = res.message
    if (res.ok) onData(res)
  } catch (error) {
    message.value = error instanceof Error ? error.message : '批量办理失败'
  } finally {
    busy.value = false
  }
}

function createBatch() {
  reviewData.value = null
  confirmData.value = null
  return run(
    () => createScoreBatch(eventName.value, roundName.value),
    (res) => { batch.value = res.data },
  )
}

function process() {
  if (!batch.value) return
  reviewData.value = null
  confirmData.value = null
  return run(
    () => processScoreBatch(Number(batch.value!.id)),
    (res) => { batch.value = res.data },
  )
}

function reopen() {
  if (!batch.value) return
  return run(
    () => reopenScoreBatch(Number(batch.value!.id)),
    (res) => { batch.value = res.data },
  )
}

function review() {
  confirmData.value = null
  return run(
    () => reviewPromotion(eventName.value, roundName.value),
    (res) => { reviewData.value = res.data },
  )
}

function confirm() {
  return run(
    () => confirmPromotion(eventName.value, roundName.value),
    (res) => { confirmData.value = res.data },
  )
}
</script>

<style scoped>
.batch-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  margin: 12px 0;
}
.batch-meta { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
.muted { color: var(--muted); font-size: 12px; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: 12px; }
.badge-ok { background: #dcfce7; color: #166534; }
.badge-danger { background: #fee2e2; color: #991b1b; }
.badge-warn { background: #fef9c3; color: #854d0e; }
.promotion-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 12px;
  margin-top: 16px;
}
.danger-card { border-color: #fecaca; background: #fef2f2; }
</style>
