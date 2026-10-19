import React from "react";

// 「你的团队」：把链上的五个角色摊开，一眼看出谁在等你。
// 参考 WorkBuddy 的同事面板：一个人一张卡，状态直接写在卡上，按钮点进去就干。
// 与「现在该做什么」的区别：那边是动作清单，这边是责任人和卡点。

const STATE_TEXT = {
  waiting: "等你",
  blocked: "被挡住",
  idle: "空闲",
  done: "已完成",
};

export default function TeamStrip({ members, meta, allowed, onGoTo }) {
  const list = (members || []).filter(
    (member) => !allowed || allowed.length === 0 || allowed.includes(member.target),
  );
  if (list.length === 0) return null;

  const waiting = list.filter((member) => member.state === "waiting").length;
  const blocked = list.filter((member) => member.state === "blocked").length;

  return (
    <section className="pmx-section pmx-team">
      <div className="pmx-section__head">
        <h2>你的团队</h2>
        <span className="pmx-muted">
          {waiting > 0
            ? `${waiting} 个角色在等你${blocked > 0 ? `，${blocked} 个被上游挡住` : ""}`
            : blocked > 0
              ? `${blocked} 个角色被上游挡住`
              : "五个角色都空闲，可以交新活"}
        </span>
      </div>

      <ul className="pmx-team__grid">
        {list.map((member) => (
          <li
            key={member.key}
            className={`pmx-team__card is-${member.state}`}
          >
            <div className="pmx-team__top">
              <span className="pmx-team__dot" aria-hidden="true" />
              <span className="pmx-team__name">{member.name}</span>
              <span className="pmx-team__state">{STATE_TEXT[member.state] || member.state}</span>
            </div>
            <p className="pmx-team__duty">{member.duty}</p>
            <p className="pmx-team__line">{member.stateText}</p>
            <button
              type="button"
              className="pmx-team__action"
              onClick={() => onGoTo(member.target)}
            >
              {member.action}
            </button>
          </li>
        ))}
      </ul>

      {meta && meta.waiting > 0 && (
        <p className="pmx-team__hint">
          黄色卡片表示这一步卡在你这儿：点开它按提示做完，下一个角色才能接手。
        </p>
      )}
    </section>
  );
}
