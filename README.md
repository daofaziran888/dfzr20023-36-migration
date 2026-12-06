# 海洋牧场监测管理平台

养殖企业登记养殖区、记录水质检测与投喂数据，追踪鱼苗投放到收获的全周期。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 养殖区登记 | `aquafarm` | 养殖区 | 海域编号、养殖品种、投放密度 |
| 水质检测 | `water_test` | 水质记录 | 监测点位、pH值、溶解氧 |
| 投喂记录 | `feed_log` | 投喂批次 | 饲料类型、投喂量、投喂时间 |
| 鱼苗投放 | `fry_batch` | 鱼苗批次 | 鱼苗品种、投放数量、来源苗场 |
| 收获批次 | `harvest` | 收获批次 | 收获日期、养殖区、出塘规格 |
| 设备维护 | `equip_maint` | 养殖设备 | 设备名称、安装位置、型号 |
| 疫病防治 | `disease_ctrl` | 防治记录 | 养殖区、病症描述、用药名称 |
| 环境观测 | `env_observe` | 环境数据 | 观测日期、气温、海风等级 |
| 人员排班 | `schedule` | 值班记录 | 值班日期、值班人员、负责区域 |
| 销售合同 | `sale_contract` | 销售合同 | 合同编号、收购商、品种 |
| 船只调度 | `ship_schedule` | 作业船只 | 船名、船号、作业类型 |
| 环境评估 | `env_assess` | 评估报告 | 评估日期、评估区域、评估指标 |
| 溯源链 | `trace_link` | 溯源码 | 产品批次、溯源码、养殖区 |
| 巡塘记录 | `patrol` | 巡塘日志 | 巡塘日期、巡塘区域、异常现象 |
| 饲料采购 | `feed_purchase` | 采购记录 | 采购日期、供应商、饲料类型 |
| 质量检测 | `quality` | 质检报告 | 检测日期、检测批次、检测项目 |
| 证照管理 | `certificate` | 资质证照 | 证照名称、发证机关、有效期 |
| 亲本管理 | `parent_fish` | 亲本档案 | 亲本编号、品种、来源 |
| 成本核算 | `cost_calc` | 成本科目 | 科目名称、费用类型、金额 |
| 合规检查 | `audit_check` | 检查记录 | 检查日期、检查部门、检查内容 |
| 码段迁移对照单 | `batch_migration` | 迁移映射 | 旧批次名、统一批次标识、养殖区、产地印章 |
| 扫码查验记录 | `scan_record` | 扫码查验 | 纸码、旧批次名、统一批次标识、产地印章、客户事件号 |

## 批次迁移（旧批次名 → 带归属的统一批次标识）

溯源链与质量检测原先各自存批次名，迁移后统一为「带养殖区归属的统一批次标识」，
同名旧批次（如两个养殖区都打印 `P88`）必须映射成互相独立的批次身份。相关接口在
`/api/migration` 下，工作台页面为「批次迁移工作台」（路由 `/migration`）：

| 接口 | 作用 |
| --- | --- |
| `POST /api/migration/mapping/{id}/switch` | 管理员应用新批次映射（切换对照单，重复切换幂等） |
| `GET  /api/migration/lookup` | 旧纸码/旧批次回查，切换后仍能查到当时真实发生的查验与旧报告 |
| `POST /api/migration/scan` | 受理扫码查验（在线/离线），按客户事件号幂等，一次有效查验不双计 |
| `POST /api/migration/scan/flush` | 离线旧终端复联后回传原查验结果，按真实产地印章解析归属 |
| `POST /api/migration/scan/verify` | 待归属/待核查人工核验，责任到人后才出回执，未知归属不放行 |
| `POST /api/migration/quality/correct` | 质检更正走统一批次标识，按区位只影响本区待发布码 |

关键规则：

- **独立身份**：同一旧批次名在不同养殖区映射为不同统一批次标识，互不串号。
- **印章优先**：带产地印章的旧码只能归到印章一致的批次；同名且无证据的进入「待归属」，
  无任何生效映射的旧码进入「待核查」并只呈现原始码，均不产生有效放行。
- **离线与回写**：离线查验先落「待回传」，复联后按印章解析；扫码数按纸码精确回写溯源链，
  重复提交或重复迁移不会把扫码次数记到同名另一批次。
- **区位隔离**：质检更正只能用同区位、生效对照单，且须等旧查询真实印章匹配；
  更正只更新本区仍待发布的码，他区已发出的真实回执不失效、不改成未知，也不得借用他区报告放行。
- **发布门禁**：溯源码「扫码发布」要求存在区位一致的生效映射，且没有卡住该批次的待归属/待核查/待回传查验。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
