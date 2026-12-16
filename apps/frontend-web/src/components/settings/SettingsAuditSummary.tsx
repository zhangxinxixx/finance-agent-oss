import { ArrowLeft } from "lucide-react";
import { Link } from "react-router-dom";

export function SettingsAuditSummary({
  entriesCount,
  rollbackableCount,
  selectedAuditId,
  scopeLabel,
}: {
  entriesCount: number;
  rollbackableCount: number;
  selectedAuditId: string | null;
  scopeLabel: string;
}) {
  return (
    <div>
      <header className="v338-page-head">
        <div className="v338-page-head-title">
          <h1>设置审计</h1>
          <span className="v338-page-head-meta">配置与数据源变更历史、前后快照对比及安全回滚</span>
        </div>
        <div className="v338-page-head-actions">
          <Link to="/settings" className="v338-btn v338-btn-sm">
            <ArrowLeft size={13} aria-hidden="true" />
            返回设置
          </Link>
        </div>
      </header>

      <div className="v338-kv-strip-4">
        <div className="v338-kv-cell">
          <span className="v338-kv-label">总事件数</span>
          <span className="v338-kv-value">{entriesCount}</span>
          <span className="v338-kv-sub">当前筛选范围内已登记记录</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">可回滚事件</span>
          <span className="v338-kv-value">{rollbackableCount}</span>
          <span className="v338-kv-sub">非密钥且非二次回滚条目</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">当前选中</span>
          <span className="v338-kv-value !font-sans !text-[16px]">{selectedAuditId ? "已选择" : "未选择"}</span>
          <span className="v338-kv-sub">右侧查看前后配置结构</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">审计范围</span>
          <span className="v338-kv-value !font-sans !text-[16px]">{scopeLabel}</span>
          <span className="v338-kv-sub">密钥值全程脱敏不展示</span>
        </div>
      </div>
    </div>
  );
}
