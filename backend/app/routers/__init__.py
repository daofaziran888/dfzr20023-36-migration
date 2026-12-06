"""业务路由汇总：所有模块共用一套资源路由，外加跨模块API与批次迁移路由。"""
from __future__ import annotations

from app.routers import resource
from app.routers import cross_module
from app.routers import migration

# 迁移路由含 /api/migration 固定前缀，须在动态 /api/{module} 资源路由之前注册。
ROUTERS = [migration, resource, cross_module]

# Export resource router for backward compatibility
router = resource.router
