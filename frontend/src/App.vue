<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">赛事编排协作台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">赛事经理、裁判组和参赛队伍协同编排赛程、登记比赛成绩、处理争议申诉并生成最终排名。</span>
        <span class="head-user">当前值班：应用开发组</span>
      </header>
      <RouterView />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "赛事管理", path: "/event" }, { label: "参赛队伍", path: "/team" }, { label: "赛程编排", path: "/schedule" }, { label: "成绩登记", path: "/score" }, { label: "成绩批量确认", path: "/score-batch" }, { label: "排名统计", path: "/ranking" }, { label: "争议申诉", path: "/protest" }, { label: "场地管理", path: "/venue" }, { label: "裁判管理", path: "/referee" }, { label: "器材管理", path: "/equipment" }, { label: "志愿者管理", path: "/volunteer" }, { label: "媒体管理", path: "/media" }, { label: "直播管理", path: "/broadcast" }, { label: "开闭幕式", path: "/ceremony" }, { label: "兴奋剂检测", path: "/doping" }, { label: "医疗保障", path: "/medical" }, { label: "安保管理", path: "/security" }, { label: "票务管理", path: "/ticket" }, { label: "赞助商管理", path: "/sponsor" }, { label: "队伍报到", path: "/team_checkin" }, { label: "证书制作", path: "/certificate" }]
</script>
