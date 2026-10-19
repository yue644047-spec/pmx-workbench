import React from "react";
import { Tag } from "@carbon/react";

// 外壳：按「个人工作台」的形态重排
// 左侧 = 项目与模块（像工作台的项目/队列），右侧 = 当前选中的内容。
// 专业标签被降级成白话模块名：数据 / 分析 / 报告 / 论文复现 / 签署与审计；引擎属运维，收进设置。
export const MODULES = [
  { key: "intake", label: "开始", hint: "把文档交给系统：它先看懂，再只问拦路的问题" },
  { key: "chain", label: "概览", hint: "这个项目现在走到哪一步" },
  { key: "datasets", label: "数据", hint: "导入文件、质量检查、锁定数据" },
  { key: "nlme", label: "分析", hint: "用数据算群体参数" },
  { key: "report", label: "报告", hint: "审批和归档报告" },
  { key: "reproduce", label: "论文复现", hint: "把论文里的算法和数据跑一遍" },
  { key: "quality", label: "签署与审计", hint: "谁在什么时候签了什么" },
];

const SETTINGS_MODULE = { key: "engine", label: "引擎与设置", hint: "引擎目录、运行环境" };

export default function Shell({
  projects, currentProject, onChangeProject, active, onNavigate,
  inbox, user, children, onCreateProject, onLogout, allowed,
}) {
  // 只渲染服务端允许的入口；没拿到清单（例如接口失败）时全部显示，避免整屏空白
  const items = allowed && allowed.length
    ? MODULES.filter((module) => allowed.includes(module.key))
    : [...MODULES];
  return (
    <div className="pmx-shell">
      <aside className="pmx-rail">
        <div className="pmx-rail__brand">定量药理学工作台</div>

        <div className="pmx-rail__section pmx-rail__section--row">
          <span>项目</span>
          <button type="button" className="pmx-rail__add" onClick={onCreateProject}
                  title="新建项目">＋</button>
        </div>
        <ul className="pmx-rail__list">
          {(projects || []).map((project) => (
            <li key={project.id}>
              <button
                type="button"
                className={"pmx-rail__item" + (project.id === currentProject ? " is-active" : "")}
                onClick={() => onChangeProject(project.id)}
                title={`${project.code} · ${project.name}`}
              >
                <span className="pmx-rail__name">{project.name}</span>
                <span className="pmx-rail__meta">{project.state}</span>
              </button>
            </li>
          ))}
          {(projects || []).length === 0 && (
            <li className="pmx-rail__empty">还没有项目</li>
          )}
        </ul>

        <div className="pmx-rail__section">这个项目</div>
        <ul className="pmx-rail__list">
          {items.map((module) => (
            <li key={module.key}>
              <button
                type="button"
                className={"pmx-rail__item" + (module.key === active ? " is-active" : "")}
                onClick={() => onNavigate(module.key)}
                title={module.hint}
              >
                <span className="pmx-rail__name">{module.label}</span>
              </button>
            </li>
          ))}
        </ul>

        <div className="pmx-rail__section">设置</div>
        <ul className="pmx-rail__list">
          {(allowed && allowed.includes(SETTINGS_MODULE.key)) || !allowed ? (
          <li>
            <button
              type="button"
              className={"pmx-rail__item" + (active === SETTINGS_MODULE.key ? " is-active" : "")}
              onClick={() => onNavigate(SETTINGS_MODULE.key)}
              title={SETTINGS_MODULE.hint}
            >
              <span className="pmx-rail__name">{SETTINGS_MODULE.label}</span>
            </button>
          </li>
          ) : null}
        </ul>

        <div className="pmx-rail__section">待我处理</div>
        <ul className="pmx-rail__list">
          {(inbox || []).map((item, index) => (
            <li key={`${item.kind}-${index}`}>
              <button
                type="button"
                className="pmx-rail__item pmx-rail__item--todo"
                onClick={() => onNavigate(item.target)}
                title={item.hint}
              >
                <span className="pmx-rail__name">{item.title}</span>
              </button>
            </li>
          ))}
          {(inbox || []).length === 0 && (
            <li className="pmx-rail__empty">没有待你处理的事</li>
          )}
        </ul>

        <div className="pmx-rail__footer">
          <div className="pmx-rail__user">
            <Tag type="gray" size="sm">{user || "未登录"}</Tag>
            <button type="button" className="pmx-rail__logout" onClick={onLogout}>登出</button>
          </div>

        </div>
      </aside>

      <main className="pmx-main">{children}</main>
    </div>
  );
}
