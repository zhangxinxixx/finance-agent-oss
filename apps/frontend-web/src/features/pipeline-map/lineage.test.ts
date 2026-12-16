import { describe, expect, it } from "vitest";
import type { Call, PipelineDay } from "@/adapters/dailyPipeline";
import { chains, dormant } from "./catalog";
import { beijingDay, callNode, clockNode, connections, evidenceFor, flagFor, nodeIndex, relatedNodes, scheduleNode } from "./lineage";

describe("调度中心 · 每日链路", () => {
  it("每条依赖都有明确上下游，禁止跨列循环和孤立节点", () => {
    expect(nodeIndex.size).toBe(chains.length);
    for (const edge of connections) {
      expect(nodeIndex.get(edge.source)!.col).toBeLessThan(nodeIndex.get(edge.target)!.col);
    }
    for (const node of chains) expect(relatedNodes(node.id).size).toBeGreaterThan(1);
  });
  it("高亮完整祖先与后代，不混入共用一份输入的旁支", () => {
    expect([...relatedNodes("flash")].sort()).toEqual(["wire","collectNews","events","flash","eventPage"].sort());
    const report = relatedNodes("report");
    for (const id of ["economy","cme","quotes","wire","premarket"]) expect(report.has(id)).toBe(true);
    expect(report.has("sim")).toBe(false);
  });
  it("同名角色按任务身份区分手动、盘前与定时报，未知调用不强行挂到日报", () => {
    const event: Call = { kind:"gold_macro_daily_manual", caller:"macro_causal_reviewer", model:"x",
      provider:"local", requested:null, business_day:"2026-12-11", effort:null, at:"2026-12-11T16:35:10Z",
      run_id:"different", audit_id:"a", request_sha256:null, status:"success" };
    expect(beijingDay(new Date(event.at))).toBe("2026-12-12");
    expect(callNode(event)).toBe("manual");
    expect(callNode({...event,kind:"gold_macro_daily_noon"})).toBe("report");
    expect(callNode({...event,kind:"gold_macro_weekly"})).toBe("report");
    expect(clockNode("gold_macro_weekly_sunday")?.id).toBe("report");
    expect(callNode({...event,kind:"premarket"})).toBe("premarket");
    expect(callNode({...event,kind:null})).toBeNull();
    expect(evidenceFor(nodeIndex.get("report")!,undefined,[event]).models).toEqual([]);
  });
  it("实际计划可来自第二个代码位置或系统定时器，停用项不冒充盘前触发", () => {
    expect(clockNode("daily_yields_refresh_schedule")?.id).toBe("macro");
    expect(clockNode("finance-agent-gold-daily-close@2026-11-30.timer")?.id).toBe("close");
    expect(dormant.daily_afternoon_analysis).toBeTruthy();
    expect(scheduleNode({schedule:"daily_afternoon_analysis",job:"premarket_job",status:"SUCCESS",run_id:"x",at:""})).toBeUndefined();
  });
  it("交付巡检、调度运行和应用任务各自保留状态", () => {
    const day: PipelineDay = { day:"2026-12-12",checked_at:"",unavailable:[],timers:null,dagster:{
      clocks:[],truncated:false,runs:[{at:"",schedule:"news_refresh_4h",job:"news_refresh_job",status:"SUCCESS",run_id:"a"}]},
      tasks:[{at:"",kind:"news_refresh",name:"news_refresh",status:"partial_success",run_id:"a",business_day:null}] };
    const info = evidenceFor(nodeIndex.get("collectNews")!,day,[],[{id:"news",status:"partial",group:"新闻",
      label:"新闻采集",cadence:"",href:"",detail:"",run_id:"a",run_state:"partial_success",schedule:null,evidence_id:null,observed_at:null}]);
    expect(flagFor(info)?.label).toBe("部分可用");
    expect(info.runs[0].status).toBe("SUCCESS");
    expect(info.tasks[0].status).toBe("partial_success");
    const failed = { ...info.runs[0], run_id:"b", status:"FAILURE" };
    // An unrelated manual failure must not replace a scheduled delivery's result.
    expect(flagFor({...info, runs:[...info.runs, {...failed, schedule:null}]} )?.label).toBe("部分可用");
    expect(flagFor({...info, runs:[...info.runs, failed]})?.label).toBe("调度 1/2 失败");
  });
});
