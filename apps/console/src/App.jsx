import React, { useEffect, useState } from "react";
import {
  Button,
  InlineLoading,
  InlineNotification,
  Tag,
  DataTable,
  Table,
  TableHead,
  TableRow,
  TableHeader,
  TableBody,
  TableCell,
  TableContainer,
  Select,
  SelectItem,
} from "@carbon/react";
import { CheckmarkFilled, ErrorFilled, Time, WarningAltFilled } from "@carbon/icons-react";
import DatasetView from "./DatasetView.jsx";
import NlmeView from "./NlmeView.jsx";
import QualityView from "./QualityView.jsx";
import AuditView from "./AuditView.jsx";
import MappingView from "./MappingView.jsx";
import UsersView from "./UsersView.jsx";
import ExportView from "./ExportView.jsx";
import OcrView from "./OcrView.jsx";
import GatesView from "./GatesView.jsx";
import EngineView from "./EngineView.jsx";
import ReportView from "./ReportView.jsx";
import ReproduceView from "./ReproduceView.jsx";
import Workspace from "./Workspace.jsx";
import IntakeView from "./IntakeView.jsx";
import RunView from "./RunView.jsx";
import SimulationView from "./SimulationView.jsx";
import ModelView from "./ModelView.jsx";
import ParamsView from "./ParamsView.jsx";
import ProjectView from "./ProjectView.jsx";
import NotificationView from "./NotificationView.jsx";
import ModelCompareView from "./ModelCompareView.jsx";
import TotpPanel from "./TotpPanel.jsx";
import LoginView from "./LoginView.jsx";
import TeamStrip from "./TeamStrip.jsx";
import { clearSession, getToken, getUserId } from "./auth.js";
import { authHeaders } from "./api.js";

// 身份不再写死在任何视图里：请求头由 api.js 的 authHeaders() 统一给出，
// 真正的凭据由 auth.js 的 fetch 封装注入（有令牌带 Authorization，并删掉 X-User-Id）。

const STATE_STYLE = {
  已放行: { tag: "green", Icon: CheckmarkFilled, label: "已放行" },
  已批准: { tag: "green", Icon: CheckmarkFilled, label: "已批准" },
  已归档: { tag: "green", Icon: CheckmarkFilled, label: "已归档" },
  阻断: { tag: "red", Icon: ErrorFilled, label: "阻断" },
  待办: { tag: "yellow", Icon: WarningAltFilled, label: "待办" },
};

function stateVisual(state, reached) {
  // 「待审批」「待办」是可行动的待办，不是"未到达"：用黄色，别和灰色混为一谈
  if (!reached) {
    if (typeof state === "string" && state.includes("待")) {
      return { tag: "yellow", Icon: WarningAltFilled, label: state };
    }
    return { tag: "gray", Icon: Time, label: state };
  }
  return STATE_STYLE[state] || { tag: "blue", Icon: CheckmarkFilled, label: state };
}

function formatRate(value) {
  return `${(Number(value || 0) * 100).toFixed(1)}%`;
}

// 需要项目的屏：没有项目时统一给「先选一个项目」，不要各屏各写一套空态。
// chain 不在其中：它本来就要在「还没建项目」时显示链路起点。
const PROJECT_TABS = new Set(["datasets", "intake", "nlme", "runs", "models",
                              "report", "quality", "reproduce", "project",
                              "notifications", "compare"]);

// 与项目无关的屏：顶栏别写「未选择项目」，否则看起来像这些屏缺前置条件。
const GLOBAL_TABS = new Set(["params", "audit", "users", "engine"]);

export default function App() {
  const [overview, setOverview] = useState(null);
  const [projectId, setProjectId] = useState("");
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState("intake");
  const [currentUser, setCurrentUser] = useState(getUserId());
  const [loggedIn, setLoggedIn] = useState(Boolean(getToken()));
  const [allowedModules, setAllowedModules] = useState(null);
  const [securityOpen, setSecurityOpen] = useState(false);
  const [nextSteps, setNextSteps] = useState([]);
  const [dbInfo, setDbInfo] = useState(null);
  const [inbox, setInbox] = useState([]);
  const [team, setTeam] = useState([]);
  const [teamMeta, setTeamMeta] = useState(null);

  useEffect(() => {
    // 没登录就别发：以前每个请求都自带 X-User-Id，所以登录前发也能成功，
    // 把「未登录就请求」这个 bug 一直遮着；改走令牌后它会变成一条 401 横幅（P0-5）。
    if (!loggedIn) return;
    const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : "";
    setLoading(true);
    fetch(`/api/v1/console/overview${query}`, { headers: authHeaders() })
      .then(async (res) => {
        if (!res.ok) {
          const problem = await res.json().catch(() => ({}));
          throw new Error(`${problem.code || res.status}：${problem.detail || res.statusText}`);
        }
        return res.json();
      })
      .then((body) => {
        setOverview(body.data);
        setError(null);
      })
      .catch((err) => setError(err.message))
      .finally(() => setLoading(false));
  }, [loggedIn, projectId]);

  useEffect(() => {
    if (!overview?.project) return;
    fetch(`/api/v1/console/inbox?project_id=${encodeURIComponent(overview.project)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setInbox(body.data || []))
      .catch(() => setInbox([]));
  }, [overview?.project]);

  useEffect(() => {
    if (!loggedIn) return;
    fetch(`/api/v1/console/navigation${overview?.project ? `?project_id=${encodeURIComponent(overview.project)}` : ""}`)
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => {
        const allowed = (body.data || []).filter((m) => m.allowed).map((m) => m.key);
        setAllowedModules(allowed);
        // 当前页签被隐藏时必须跳到第一个可见入口，否则会出现"左栏没有了、右边还显示着"
        setTab((current) => (allowed.includes(current) ? current : (allowed[0] || current)));
      })
      .catch(() => setAllowedModules(null));
  }, [loggedIn, overview?.project]);

  useEffect(() => {
    if (!overview?.project) return;
    fetch(`/api/v1/console/next-steps?project_id=${encodeURIComponent(overview.project)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setNextSteps(body.data || []))
      .catch(() => setNextSteps([]));
  }, [overview?.project]);

  // 团队面板：与 next-steps 同一时机取，失败就整块不渲染（不拿假数据顶替）
  useEffect(() => {
    if (!overview?.project) { setTeam([]); setTeamMeta(null); return; }
    fetch(`/api/v1/console/team?project_id=${encodeURIComponent(overview.project)}`,
          { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => {
        setTeam(body.data || []);
        setTeamMeta(body.meta || null);
      })
      .catch(() => { setTeam([]); setTeamMeta(null); });
  }, [overview?.project]);

  const createProject = async () => {
    const code = window.prompt("新项目编号（例如 P-2026-01）");
    if (!code) return;
    const name = window.prompt("项目名称（例如 某创新药 I 期）");
    if (!name) return;
    // 适应症是立项材料的必填项：服务端缺它会直接 400（PRJ.FIELD_MISSING）。
    // 早先这里写死空字符串，等于「新建项目」这个按钮从来没成功过。
    const indication = window.prompt("适应症（必填，例如 2 型糖尿病）");
    if (!indication) return;
    // 负责人 = 当前登录的人。写死 admin 会让 u-dm 建的项目归到别人名下（P0-5）
    const currentUser = getUserId();
    try {
      const res = await fetch("/api/v1/prj/projects", {
        method: "POST",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ code, name, indication, region: "NMPA",
                               data_class: "受控", owner_id: currentUser,
                               compliance_owner_id: "compliance.officer" }),
      });
      const body = await res.json();
      if (!res.ok) throw new Error(`${body.code || res.status}：${body.detail || body.title || ""}`);
      setProjectId(body.data.project_id);
    } catch (err) {
      window.alert(`新建项目失败：${err.message}`);
    }
  };

  useEffect(() => {
    // 只在「概览」页需要这份环境信息；别的角色看不到概览时不该发这个请求（会 403 刷控制台）
    if (tab !== "chain") return;
    fetch("/api/v1/system/database", { headers: authHeaders() })
      .then(async (res) => {
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        return body;
      })
      .then((body) => setDbInfo(body.data))
      .catch(() => setDbInfo(null));
  }, [tab]);

  if (!loggedIn) {
    return (
      <LoginView
        onLoggedIn={(userId) => { setCurrentUser(userId); setLoggedIn(true); }}
      />
    );
  }

  return (
        <Workspace
      projects={(overview?.projects || []).map((item) => ({
        id: item.id, code: item.code, name: item.name, state: item.state,
      }))}
      currentProject={overview?.project || ""}
      onChangeProject={(id) => setProjectId(id)}
      active={tab}
      onNavigate={(key) => setTab(key)}
      allowed={allowedModules}
      inbox={inbox}
      onCreateProject={createProject}
      user={currentUser || "未登录"}
      onOpenSecurity={() => setSecurityOpen(true)}
      onLogout={async () => { const { logout } = await import("./auth.js");
                              await logout(); clearSession();
                              setLoggedIn(false); }}
    >
      {securityOpen && <TotpPanel onClose={() => setSecurityOpen(false)} />}
      <header className="pmx-topbar">
        <span className="pmx-topbar__title">
          {GLOBAL_TABS.has(tab)
            ? "工作台级 · 与项目无关"
            : overview?.projects?.find((item) => item.id === overview?.project)?.name || "未选择项目"}
        </span>
        <span className="pmx-header__meta">
          <Tag type="red">DEV</Tag>
          <span className="pmx-mono">身份为本地模拟 · 只读为主</span>
        </span>
      </header>


      {error && (
        <InlineNotification
          kind="error"
          lowContrast
          title="总览接口失败"
          subtitle={`${error}（该区块单独降级，其余数据不受影响）`}
        />
      )}

      {loading && !overview && (
        <div className="pmx-loading">
          <InlineLoading description="正在读取链路状态…" />
        </div>
      )}

      {/* 需要项目的屏：没有项目时给一句「先选项目」，而不是无限转圈。
          以前这些视图拿到空 projectId 就直接发请求或一直 loading，
          看起来像坏了，其实是没东西可看。 */}
      {PROJECT_TABS.has(tab) && !overview?.project && (
        <section className="pmx-section" data-testid="project-required">
          <h2>先选一个项目</h2>
          <p className="pmx-muted">
            数据、分析、结果、报告都挂在项目下。没有项目时这些屏没有内容可看，
            所以这里不假装在加载。
          </p>
          <div className="pmx-actions">
            <Button size="sm" onClick={createProject}>建一个项目</Button>
          </div>
        </section>
      )}

      {overview?.project && tab === "models" && <ModelView projectId={overview.project} />}

      {tab === "params" && <ParamsView />}
      {overview?.project && tab === "simulate" && <SimulationView projectId={overview.project} />}
      {overview?.project && tab === "compare" && <ModelCompareView projectId={overview.project} />}

      {overview?.project && tab === "runs" && <RunView projectId={overview.project} />}

      {overview?.project && tab === "intake" && (
        <>
          <TeamStrip members={team} meta={teamMeta} allowed={allowedModules} onGoTo={setTab} />
          <IntakeView projectId={overview.project}
                      onGoTo={(key) => setTab(key)} />
        </>
      )}

      {overview?.project && tab === "datasets" && <DatasetView projectId={overview.project} />}
      {/* mapping / export 自己带「先选项目」的兜底，所以无条件渲染；
          再加 overview?.project 守卫会把兜底也挡掉，变成整片空白。 */}
      {tab === "mapping" && <MappingView projectId={overview?.project || ""} />}
      {tab === "ocr" && <OcrView projectId={overview?.project || ""} />}
      {overview?.project && tab === "nlme" && <NlmeView projectId={overview.project} />}
      {overview?.project && tab === "quality" && <QualityView projectId={overview.project} />}
      {tab === "gates" && <GatesView projectId={overview?.project || ""} />}
      {tab === "audit" && <AuditView />}
      {tab === "users" && <UsersView projects={overview?.projects || []} />}
      {overview?.project && tab === "project" && <ProjectView projectId={overview.project} />}
      {overview?.project && tab === "notifications" && <NotificationView projectId={overview.project} />}
      {tab === "engine" && <EngineView />}
      {overview?.project && tab === "report" && <ReportView projectId={overview.project} />}
      {tab === "export" && <ExportView projectId={overview?.project || ""} />}
      {overview?.project && tab === "reproduce" && <ReproduceView projectId={overview.project} />}

      {tab === "chain" && overview && (
        <>
          <TeamStrip members={team} meta={teamMeta} allowed={allowedModules} onGoTo={setTab} />
          {nextSteps.length > 0 && (
            <section className="pmx-section pmx-next">
              <h2>现在该做什么</h2>
              <ol className="pmx-next__list">
                {nextSteps.map((step, index) => (
                  <li key={`${step.target}-${index}`}>
                    <button type="button" className="pmx-next__action"
                            onClick={() => setTab(step.target)}>
                      {step.action}
                    </button>
                    <span className="pmx-muted">{step.why}</span>
                  </li>
                ))}
              </ol>
            </section>
          )}

          <section className="pmx-section pmx-guide">
            <h2>从这里开始</h2>
            <ol className="pmx-guide__steps">
              <li><strong>第一步 · 导入数据</strong>：点左边「数据」→「选择我的数据文件」，
                  选一个表格文件（CSV），系统会自动登记并做质量检查。</li>
              <li><strong>第二步 · 锁定数据</strong>：同一页会问你要两个同事的账号签字，
                  签完这份数据就被锁住、不能再改（这是合规要求的「四眼」）。</li>
              <li><strong>第三步 · 算结果</strong>：点左边「分析」算参数，点「报告」看生成的报告。</li>
            </ol>
            <p className="pmx-muted">
              现在演示项目是「P-DEMO 某创新药 I 期」，里面已有一份锁好的数据和一份报告，可以先照着看。
            </p>
          </section>

          <section className="pmx-section">
            <div className="pmx-section__head">
              <h2>项目</h2>
              <Select
                id="project-select"
                labelText="切换项目"
                hideLabel
                size="sm"
                value={overview.project}
                onChange={(e) => setProjectId(e.target.value)}
              >
                {overview.projects.map((p) => (
                  <SelectItem key={p.id} value={p.id} text={`${p.code} · ${p.name}（${p.state}）`} />
                ))}
              </Select>
            </div>
            {/* 横向链路条：读法是「一段接一段」，前段不通则下游一律不可达（显示"上游未通"） */}
            <ol className="pmx-chain">
              {overview.chain.map((step, index) => {
                const visual = stateVisual(step.state, step.reached);
                const Icon = visual.Icon;
                const upstreamBlocked =
                  index > 0 && !overview.chain.slice(0, index).every((s2) => s2.reached);
                return (
                  <li
                    key={step.gate}
                    className={
                      "pmx-chain__node" +
                      (step.reached ? " is-reached" : "") +
                      (upstreamBlocked ? " is-blocked" : "")
                    }
                  >
                    <span className="pmx-chain__gate pmx-mono">{step.gate}</span>
                    <span className="pmx-chain__name">{step.name}</span>
                    <span className="pmx-chain__state">
                      <Icon size={16} />
                      <Tag type={visual.tag} size="sm">
                        {visual.label}
                      </Tag>
                    </span>
                    <span className="pmx-chain__evidence">
                      {upstreamBlocked ? "上游未通" : step.reached ? step.evidence : "-"}
                    </span>
                  </li>
                );
              })}
            </ol>
          </section>

          <div className="pmx-columns">
            <section className="pmx-section">
              <h2>我的数据（{overview.datasets.length}）</h2>
              {overview.datasets.length === 0 ? (
                <p className="pmx-empty">
                  还没有数据集。先在数据抽取域导入文件并登记，再走质量校验与锁库。
                </p>
              ) : (
                <DataTable
                  rows={overview.datasets.map((d, i) => ({ id: String(i), ...d }))}
                  headers={[
                    { key: "ref", header: "数据集" },
                    { key: "layer", header: "层级" },
                    { key: "object_key", header: "地址（对象存储）" },
                    { key: "locked", header: "锁库" },
                  ]}
                  isSortable
                  size="sm"
                >
                  {({ rows, headers, getHeaderProps, getTableProps }) => (
                    <TableContainer className="pmx-table-wrap">
                      <Table {...getTableProps()} size="sm">
                        <TableHead>
                          <TableRow>
                            {headers.map((header) => (
                              <TableHeader {...getHeaderProps({ header })} key={header.key}>
                                {header.header}
                              </TableHeader>
                            ))}
                          </TableRow>
                        </TableHead>
                        <TableBody>
                          {rows.map((row) => (
                            <TableRow key={row.id}>
                              {row.cells.map((cell) => (
                                <TableCell key={cell.id} className="pmx-mono">
                                  {cell.info.header === "locked"
                                    ? cell.value
                                      ? "已锁库"
                                      : "未锁库"
                                    : cell.info.header === "object_key"
                                      ? <span className="pmx-addr" title={cell.value || ""}>
                                          {cell.value || "—"}
                                        </span>
                                      : cell.value}
                                </TableCell>
                              ))}
                            </TableRow>
                          ))}
                        </TableBody>
                      </Table>
                    </TableContainer>
                  )}
                </DataTable>
              )}
            </section>

            <section className="pmx-section">
              <h2>任务队列</h2>
              <dl className="pmx-stats">
                <div>
                  <dt>运行中</dt>
                  <dd className="pmx-mono">{overview.running.length}</dd>
                </div>
                <div>
                  <dt>排队中</dt>
                  <dd className="pmx-mono">{overview.queue.length}</dd>
                </div>
                <div>
                  <dt>可调度</dt>
                  <dd className="pmx-mono">
                    {overview.queue.filter((q) => q.dispatchable).length} 条
                  </dd>
                </div>
              </dl>
              {overview.queue.length === 0 ? (
                <p className="pmx-empty">队列为空。提交任务后这里显示优先级与配额占用。</p>
              ) : (
                <ul className="pmx-list">
                  {overview.queue.slice(0, 6).map((item) => (
                    <li key={item.task}>
                      <span className="pmx-mono">{item.task}</span>
                      <Tag type={item.priority === "生产" ? "red" : "cool-gray"} size="sm">
                        {item.priority}
                      </Tag>
                      <span className="pmx-muted">
                        {item.dispatchable ? "可调度" : item.held_reason}
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="pmx-section">
              <h2>AI 初稿待定稿</h2>
            <dl className="pmx-stats">
              <div>
                <dt>待定稿</dt>
                <dd className="pmx-mono">{overview.ai.pending}</dd>
              </div>
              <div>
                <dt>定稿率</dt>
                <dd className="pmx-mono">{formatRate(overview.ai.finalization_rate)}</dd>
              </div>
              <div>
                <dt>驳回率</dt>
                <dd className="pmx-mono">{formatRate(overview.ai.rejection_rate)}</dd>
              </div>
            </dl>
            <p className="pmx-muted">
              定稿率过低说明 AI 产出没人看；驳回率过高说明提示词或数据要改。这两项是审计会问的数。
            </p>
            {Object.keys(overview.ai.by_kind || {}).length > 0 && (
              <ul className="pmx-list">
                {Object.entries(overview.ai.by_kind).map(([kind, stat]) => (
                  <li key={kind}>
                    <span>{kind}</span>
                    <span className="pmx-mono">
                      待定稿 {stat.pending} / 共 {stat.total} · 定稿率 {formatRate(stat.finalization_rate)}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          </div>

          <section className="pmx-section">
            <h2>运行环境（数据库）</h2>
            <p className="pmx-muted">
              只显示后端类型、地址、版本与连通性，**不含用户名与密码**——连接串进浏览器等于泄露。
            </p>
            <dl className="pmx-kv">
              <dt>后端</dt><dd className="pmx-mono">{dbInfo?.backend || "读取中…"}</dd>
              <dt>地址</dt>
              <dd className="pmx-mono">
                {dbInfo?.path || (dbInfo ? `${dbInfo.host}:${dbInfo.port}/${dbInfo.database}` : "—")}
              </dd>
              <dt>版本</dt><dd className="pmx-mono">{dbInfo?.server_version || "—"}</dd>
              <dt>连通</dt>
              <dd>
                {dbInfo?.status === "connected"
                  ? <Tag type="green" size="sm">已连接（{dbInfo.latency_ms} ms）</Tag>
                  : <Tag type="red" size="sm">{dbInfo?.status || "未知"}</Tag>}
              </dd>
              <dt>规模</dt>
              <dd className="pmx-mono">
                表 {dbInfo?.table_count ?? "—"}
                {dbInfo?.rls_policy_count !== undefined ? ` · RLS 策略 ${dbInfo.rls_policy_count}` : ""}
              </dd>
            </dl>
            {dbInfo?.note && <p className="pmx-muted">{dbInfo.note}</p>}
          </section>

          <footer className="pmx-footer">
            <span className="pmx-muted">
              数据来自 <span className="pmx-mono">/api/v1/console/overview</span>（只读聚合）。
              链路状态从各域真实记录推导，与各域接口可见的数据一致。
            </span>
            <Button kind="ghost" size="sm" onClick={() => setProjectId("")}>
              重新读取
            </Button>
          </footer>
        </>
      )}
    </Workspace>
  );
}
