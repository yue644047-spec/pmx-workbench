import React, { useCallback, useEffect, useState } from "react";
import {
  Button,
  DataTable,
  InlineLoading,
  InlineNotification,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableHeader,
  TableRow,
  Tag,
} from "@carbon/react";
import { friendlyError, friendlyDetail } from "./messages.js";
import { ArrowUp, ArrowDown } from "@carbon/icons-react";
import LockDataset from "./LockDataset.jsx";
import ImportPanel from "./ImportPanel.jsx";
import { authHeaders } from "./api.js";


// 第二屏：数据集预览与血缘（DAT-02 / DAT-04）
// 只读：预览走采样接口，血缘正查/倒查各一次；写操作不在本屏。
export default function DatasetView({ projectId }) {
  const [datasets, setDatasets] = useState([]);
  const [current, setCurrent] = useState("");
  const [preview, setPreview] = useState(null);
  const [up, setUp] = useState(null);
  const [down, setDown] = useState(null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(false);

  const auth = authHeaders();

  const refreshList = useCallback(() => {
    if (!projectId) return;
    return fetch(`/api/v1/dat/datasets?project_id=${encodeURIComponent(projectId)}`, { headers: auth })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((body) => {
        setDatasets(body.data || []);
        setCurrent((prev) => prev || (body.data?.[0]?.dataset ?? ""));
      })
      .catch((err) => setError(err.message));
  }, [projectId]);

  useEffect(() => {
    refreshList();
  }, [refreshList]);

  const load = useCallback(
    async (datasetRef) => {
      if (!projectId || !datasetRef) return;
      setLoading(true);
      setError(null);
      const code = datasetRef.split("@")[0];
      try {
        const previewRes = await fetch(`/api/v1/dat/datasets/${code}/preview`, {
          method: "POST",
          headers: { ...auth, "Content-Type": "application/json" },
          // 未锁库的版本也要能看：显式声明 allow_unlocked，否则服务端按 QG2 拒绝
          body: JSON.stringify({ project_id: projectId,
                                 version: Number(datasetRef.split("@")[1] || 1),
                                 allow_unlocked: true }),
        });
        const previewBody = await previewRes.json();
        if (!previewRes.ok) throw new Error(`${previewBody.code}：${previewBody.detail}`);
        setPreview(previewBody.data);

        const direction = async (dir) => {
          const res = await fetch(
            `/api/v1/dat/lineage?project_id=${encodeURIComponent(projectId)}&ref=${encodeURIComponent(datasetRef)}&direction=${dir}`,
            { headers: auth }
          );
          if (!res.ok) return null;
          return (await res.json()).data;
        };
        setUp(await direction("up"));
        setDown(await direction("down"));
      } catch (err) {
        setError(friendlyError(err.message));
      } finally {
        setLoading(false);
      }
    },
    [projectId]
  );

  useEffect(() => {
    if (current) load(current);
  }, [current, load]);

  const rows = (preview?.rows || []).map((row, index) => ({ id: String(index), ...row }));
  const headers = (preview?.columns || []).map((c) => ({ key: c, header: c }));

  return (
    <div className="pmx-dataset">
      <section className="pmx-section">
        <div className="pmx-section__head">
          <h2>数据集</h2>
          <div className="pmx-inline">
            {datasets.length === 0 && <span className="pmx-muted">该项目下还没有数据集</span>}
            {datasets.map((d) => (
              <Button
                key={d.dataset}
                size="sm"
                kind={d.dataset === current ? "primary" : "ghost"}
                onClick={() => setCurrent(d.dataset)}
              >
                {d.dataset} · {d.layer} · {d.locked ? "已锁库" : "未锁库"}
              </Button>
            ))}
          </div>
        </div>
      </section>

      <section className="pmx-section">
        <ImportPanel projectId={projectId} onRegistered={() => refreshList()} />
      </section>

      {current && (datasets.find((d) => d.dataset === current) || {}).locked === false && (
        <section className="pmx-section">
          <LockDataset datasetRef={current}
                      onLocked={() => { refreshList(); load(current); }} />
        </section>
      )}

      {error && (
        <InlineNotification kind="error" lowContrast title="读取失败"
                            subtitle={`${error}（本区块单独降级）`} />
      )}
      {loading && (
        <div className="pmx-loading">
          <InlineLoading description="读取预览与血缘…" />
        </div>
      )}

      {preview && (
        <div className="pmx-columns pmx-columns--dataset">
          <section className="pmx-section">
            <h2>数据内容（{preview.dataset}）</h2>
            {(() => {
              const meta = (datasets || []).find((d) => d.dataset === preview.dataset) || {};
              return (
                <dl className="pmx-kv">
                  <dt>数据地址</dt>
                  <dd className="pmx-mono">{meta.object_key || "—"}</dd>
                  <dt>内容哈希</dt>
                  <dd className="pmx-mono">{meta.sha256 ? `${meta.sha256.slice(0, 32)}…` : "—"}</dd>
                </dl>
              );
            })()}
            <p className="pmx-muted">
              {preview.sampling?.note}
              {preview.hidden_field_count > 0 &&
                ` · 有 ${preview.hidden_field_count} 个字段按权限未返回`}
            </p>
            {rows.length === 0 ? (
              <p className="pmx-empty">该版本没有可预览的行。</p>
            ) : (
              <DataTable rows={rows} headers={headers} size="sm">
                {({ rows: tableRows, headers: tableHeaders, getHeaderProps, getTableProps }) => (
                  <TableContainer>
                    <Table {...getTableProps()} size="sm">
                      <TableHead>
                        <TableRow>
                          {tableHeaders.map((header) => (
                            <TableHeader {...getHeaderProps({ header })} key={header.key}>
                              {header.header}
                            </TableHeader>
                          ))}
                        </TableRow>
                      </TableHead>
                      <TableBody>
                        {tableRows.map((row) => (
                          <TableRow key={row.id}>
                            {row.cells.map((cell) => (
                              <TableCell key={cell.id} className="pmx-mono">
                                {cell.value}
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
            <h2>血缘</h2>
            {[
              { key: "up", label: "正查（这个数据集从哪来）", Icon: ArrowUp, data: up },
              { key: "down", label: "倒查（谁用了它）", Icon: ArrowDown, data: down },
            ].map(({ key, label, Icon, data }) => (
              <div className="pmx-lineage" key={key}>
                <div className="pmx-lineage__head">
                  <Icon size={16} />
                  <span>{label}</span>
                </div>
                {!data || data.edges.length === 0 ? (
                  <p className="pmx-empty">没有记录。</p>
                ) : (
                  <ol className="pmx-lineage__list">
                    {data.edges.map((edge) => (
                      <li key={edge.id}>
                        <span className="pmx-mono">{edge.source}</span>
                        <span className="pmx-muted">--{edge.relation}--&gt;</span>
                        <span className="pmx-mono">{edge.target}</span>
                        {edge.external_input && (
                          <Tag type="magenta" size="sm">
                            外部输入
                          </Tag>
                        )}
                        {edge.mapping_version && (
                          <Tag type="cool-gray" size="sm">
                            {edge.mapping_version}
                          </Tag>
                        )}
                        {edge.frozen && (
                          <Tag type="green" size="sm">
                            已冻结
                          </Tag>
                        )}
                      </li>
                    ))}
                  </ol>
                )}
              </div>
            ))}
            <p className="pmx-muted">
              标「外部输入」的是无上游记录的历史数据；标「已冻结」的边在数据集锁库后不可再改写。
            </p>
          </section>
        </div>
      )}
    </div>
  );
}
