"""Human-readable views. Full JSON remains available for scoring and archiving."""

STATUS = {"match": "吻合", "conflict": "数字冲突", "insufficient": "待补证", "needs_choice": "请作者选择配置"}


def finding_text(finding):
    status = finding["status"]
    out = [f"{finding['case']} | {STATUS[status]} | table.tex:{finding['table_line']}"]
    if finding["mean"] is not None:
        out.append(f"  重算：{finding['mean']} ± {finding['sample_sd']}%（跨种子均值 ± 样本标准差）")
    if finding["refs"]:
        out.append("  证据：runs.csv，运行编号@行号：" + "，".join(finding["refs"]))
    if finding["missing_seeds"]:
        out.append("  待补种子：" + "，".join(str(s) for s in finding["missing_seeds"]))
    if status == "needs_choice":
        out.append("  这行对应哪组配置？" + " / ".join(finding["candidates"]))
    return "\n".join(out)


def local_text(receipt):
    from .host import compact

    r = receipt["result"]
    text = finding_text(compact(r))
    p = r["paper"]
    text += f"\n  原稿：{p['row']}，{p['mean']} ± {p['sample_sd']}%，声明 {p['expected_n']} 次运行"
    if "completed_n" in r:
        text += f"；记录中有 {r['completed_n']} 个已完成的所需种子"
    if "mean_matches_best_run" in r.get("reasons", []):
        best = "，".join(r["computed"]["best_run_ids"])
        text += f"\n  原稿均值恰好等于最佳单次结果，对应 {best}。请作者核对填表过程。"
    if r["status"] == "insufficient":
        text += "\n  暂留统计量为空；请核对并补齐运行记录。"
    worker = receipt["worker"]
    return text + f"\n  ARIS 已退出；本次进程树剩余 {worker['active_after_cleanup']}。"
