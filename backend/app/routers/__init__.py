"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import batch, resource

# 批量办理含固定路径（/api/score-batches、/api/ranking/...），
# 需在通用动态资源路由（/api/{module}）之前注册，避免被动态路径抢先匹配。
ROUTERS = [batch, resource]
