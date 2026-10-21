import React, { useMemo, useState } from "react";
import { Tag } from "@carbon/react";

// 工作区外壳：按定量药理专业软件的惯例组织
//   左栏 = 项目树（数据 / 模型 / 运行 / 结果 / 报告），不是功能标签
//   中间 = 当前对象的工作区（只有一个主操作）
//   底部 = 对话输入（照 DSH 的做法：说一句要做什么，由系统翻译成动作）
// 树是"对象"，不是"页面"：专业软件里点的是某个数据集/某次运行，而不是某个功能名。

export const TREE = [
  { key: "chain", label: "项目现状", group: "项目" },
  { key: "datasets", label: "我的数据", group: "我的东西" },
  { key: "intake", label: "处理新文件（论文/数据）", group: "我的东西" },
  { key: "mapping", label: "导入映射", group: "我的东西" },
  { key: "ocr", label: "识别复核", group: "我的东西" },
  { key: "nlme", label: "算参数", group: "算一算" },
  { key: "runs", label: "算过的结果", group: "算一算" },
  { key: "models", label: "模型（高级）", group: "算一算" },
  { key: "compare", label: "模型比较", group: "算一算" },
  { key: "params", label: "参数库", group: "算一算" },
  { key: "simulate", label: "剂量方案模拟", group: "算一算" },
  { key: "reproduce", label: "照论文重算一遍", group: "算一算" },
  { key: "report", label: "报告", group: "交付" },
  { key: "gates", label: "质量门", group: "交付" },
  { key: "export", label: "导出数据", group: "交付" },
  { key: "quality", label: "谁签过字", group: "交付" },
  { key: "audit", label: "审计记录", group: "交付" },
  { key: "notifications", label: "通知", group: "交付" },
  { key: "project", label: "成员与配额", group: "设置" },
  { key: "users", label: "用户与角色", group: "设置" },
  { key: "engine", label: "设置（高级）", group: "设置" },
];

const GROUPS = ["项目", "我的东西", "算一算", "交付", "设置"];

const QUICK_ACTIONS = [
  { label: "导入文件", target: "intake" },
  { label: "算一下数据", target: "nlme" },
  { label: "看报告", target: "report" },
  { label: "看还缺什么", target: "chain" },
];

// 极简意图识别：把一句话映射到某个动作上。
// 真正的语义理解接在 LLM 上（见 pmx/ai/reproduce.py 的注入点），这里先给出确定的几条。
function interpret(text) {
  const value = (text || "").trim();
  if (!value) return null;
  const rules = [
    { keys: ["导入", "上传", "文件", "论文", "pdf"], target: "intake", verb: "去导入" },
    { keys: ["非房室", "nca", "auc", "算"], target: "nlme", verb: "去算参数" },
    { keys: ["报告", "归档"], target: "report", verb: "去看报告" },
    { keys: ["签名", "审计", "谁签"], target: "quality", verb: "去看签署" },
    { keys: ["复现", "论文复现"], target: "reproduce", verb: "去复现" },
    { keys: ["状态", "进度", "差什么", "下一步"], target: "chain", verb: "去看状态" },
  ];
  const lowered = value.toLowerCase();
  for (const rule of rules) {
    if (rule.keys.some((key) => lowered.includes(key))) {
      return { ...rule, text: value };
    }
  }
  return { target: "", verb: "", text: value };
}

export default function Workspace({
  projects, currentProject, onChangeProject, active, onNavigate,
  inbox, user, onLogout, allowed, onCreateProject, children, onOpenSecurity,
}) {
  const [message, setMessage] = useState("");
  const [reply, setReply] = useState(null);

  const visible = useMemo(
    () => (allowed && allowed.length ? TREE.filter((item) => allowed.includes(item.key)) : TREE),
    [allowed]);

  const submit = () => {
    const intent = interpret(message);
    if (!intent) return;
    if (!intent.target) {
      setReply({ text: "我还没听懂这句。可以试试：导入数据 / 算非房室参数 / 看报告 / 看还差什么。" });
      return;
    }
    setReply({ text: `${intent.verb || "打开"}「${TREE.find((i) => i.key === intent.target)?.label}」。` });
    onNavigate(intent.target);
    setMessage("");
  };

  return (
    <div className="pmx-ws">
      <aside className="pmx-ws__tree">
        <div className="pmx-ws__brand">定量药理学工作台</div>

        <div className="pmx-ws__group">
          <div className="pmx-ws__groupHead">
            <span>项目</span>
            <button type="button" className="pmx-ws__add" onClick={onCreateProject}
                    title="新建项目">＋</button>
          </div>
          {(projects || []).map((project) => (
            <button
              key={project.id}
              type="button"
              className={"pmx-ws__node" + (project.id === currentProject ? " is-active" : "")}
              onClick={() => onChangeProject(project.id)}
            >
              <span>{project.name}</span>
              <span className="pmx-ws__state">{project.state}</span>
            </button>
          ))}
        </div>

        {GROUPS.filter((group) => group !== "项目").map((group) => {
          const items = visible.filter((item) => item.group === group);
          if (items.length === 0) return null;
          return (
            <div className="pmx-ws__group" key={group}>
              <div className="pmx-ws__groupHead"><span>{group}</span></div>
              {items.map((item) => (
                <button
                  key={item.key}
                  type="button"
                  data-testid={`tree-${item.key}`}
                  className={"pmx-ws__node" + (item.key === active ? " is-active" : "")}
                  onClick={() => onNavigate(item.key)}
                >
                  <span>{item.label}</span>
                </button>
              ))}
            </div>
          );
        })}

        <div className="pmx-ws__group">
          <div className="pmx-ws__groupHead">
            <span>需要你处理</span>
            <span className="pmx-ws__count">{inbox.length}</span>
          </div>
          {(inbox || []).slice(0, 6).map((item, index) => (
            <button key={`${item.kind}-${index}`} type="button" className="pmx-ws__todo"
                    data-testid={`inbox-${item.kind}`}
                    onClick={() => onNavigate(item.target)} title={item.hint}>
              {item.title}
            </button>
          ))}
          {(inbox || []).length === 0 && <div className="pmx-ws__empty" data-testid="inbox-empty">没有需要你处理的事</div>}
        </div>

        <div className="pmx-ws__foot">
          <Tag type="gray" size="sm">{user || "未登录"}</Tag>
          <button type="button" className="pmx-ws__logout" onClick={onOpenSecurity}>
            二次认证
          </button>
          <button type="button" className="pmx-ws__logout" onClick={onLogout}>登出</button>
        </div>
      </aside>

      <main className="pmx-ws__main">
        <div className="pmx-ws__content">{children}</div>

        <div className="pmx-ws__composer">
          {reply && <div className="pmx-ws__reply">{reply.text}</div>}
          <div className="pmx-ws__inputRow">
            <input
              className="pmx-ws__input"
              data-testid="composer-input"
              placeholder="直接用一句话说你要做什么，例如：帮我把这份论文的数据算一下"
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") submit(); }}
            />
            <button type="button" className="pmx-ws__send" onClick={submit}>发送</button>
          </div>
          <div className="pmx-ws__quick">
            {QUICK_ACTIONS.map((action) => (
              <button key={action.target} type="button" className="pmx-ws__chip"
                      onClick={() => onNavigate(action.target)}>
                {action.label}
              </button>
            ))}
          </div>
        </div>
      </main>
    </div>
  );
}
