"""Human-readable views. Full JSON remains available for scoring and archiving."""

from .table import coverage, results

STATUS = {
    "match": "吻合",
    "conflict": "数字冲突",
    "insufficient": "待补证",
    "needs_choice": "待选配置",
    "unparsed": "未解析",
}
CHANGES = {
    "added": "新增",
    "resolved": "已复核吻合",
    "reopened": "重新待查",
    "updated": "有变化",
    "unchanged": "未变化",
}
UNPARSED = {
    "duplicate_label": "行名重复，请先为每组实验指定唯一名称。",
    "unknown_variant": "配置说明中缺少这个行名，请补充 spec.json 的 variants。",
    "column_count": "请检查列数和行结束符。当前核查两列：实验组、准确率。",
    "unknown_markup": "存在尚未支持的 LaTeX 命令，请检查原行的排版。",
    "unsupported_value": "请检查数值单元格，期望格式为均值 ± 样本标准差。",
}


def metric(mean, sd):
    return f"{mean} ± {sd}%" if mean is not None and sd is not None else "未给出"


def advice(row):
    status = row["status"]
    if status == "unparsed":
        return [UNPARSED[row["reasons"][0]]]
    if status == "needs_choice":
        return ["请作者确认对应配置：" + " / ".join(row["candidates"]) + "。"]
    out = []
    if status == "insufficient":
        for issue in row["issues"]:
            code = issue["code"]
            at = "、".join(str(i) for i in issue.get("lines", []))
            if code == "duplicate_seed":
                out.append(f"种子 {issue['seed']} 重复，见第 {at} 行。")
            elif code == "duplicate_run_id":
                out.append(f"运行编号 {issue['run_id']} 重复，见第 {at} 行。")
            elif code == "incomplete_run":
                out.append(f"第 {at} 行种子 {issue['seed']} 未完成，状态为 {issue['status']}。")
            elif code == "unexpected_seed":
                out.append(f"第 {at} 行种子 {issue['seed']} 未列入预期配置。")
            elif code == "invalid_counts":
                out.append(f"第 {at} 行的正确数或测试总数无效。")
            elif code == "ledger_metric_disagrees_with_counts":
                recorded = issue["recorded_pct"]
                claim = f"为 {recorded}%" if recorded is not None else "格式无效"
                out.append(
                    f"第 {at} 行记录的准确率{claim}，按计数重算为 {issue['recomputed_pct']}%，请核对原始导出。"
                )
            elif code == "inconsistent_test_size":
                out.append(f"第 {at} 行的测试样本数存在差异，请确认测试集。")
        if row["missing_seeds"]:
            out.append("请查找种子 " + "、".join(map(str, row["missing_seeds"])) + " 的完整记录。")
        out.append("统计量暂留空，补齐或更正依据后复查。")
    if "mean_matches_best_run" in row["reasons"]:
        best = "、".join(row["computed"]["best_run_ids"])
        out.append(f"均值栏恰好等于最佳单次成绩（{best}），请核对填表过程。")
    if "mean_mismatch" in row["reasons"]:
        out.append("均值与各次准确率的算术平均值不符，请复核。")
    if "sample_sd_mismatch" in row["reasons"]:
        out.append("标准差有差异，请核对样本标准差的分母 n − 1。")
    return out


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
    r = receipt["result"]
    lines = []
    if r.get("scope", {}).get("mode") == "selected":
        lines.append(f"仅核查所选 1 行，表中共 {r['scope']['table_rows']} 个数据行。")
    if "rows" in r:
        c = coverage(r)
        lines.append(f"{r['case']} | 共 {c['total']} 行，已完成数值核验 {c['verified']} 行")
        lines.append(" · ".join(f"{name} {c[code]}" for code, name in STATUS.items()))
    for item in results(r):
        p = item["paper"]
        previous = item.get("previous")
        title = f"{r['case']} | {STATUS[item['status']]} | table.tex:{p['line']} | {p['row']}"
        if "change" in item:
            title += f" | {CHANGES[item['change']]}"
        lines.append(title)
        if previous and item["change"] != "unchanged":
            lines.append(
                f"  上次：{STATUS[previous['status']]}，原稿 {metric(previous['claimed_mean'], previous['claimed_sample_sd'])}"
            )
        if p["mean"] is not None:
            lines.append(f"  原稿：{metric(p['mean'], p['sample_sd'])}，声明 {p['expected_n']} 次运行")
        if item["computed"]:
            calc = item["computed"]
            lines.append(f"  重算：{metric(calc['mean'], calc['sample_sd'])}（均值 ± 样本标准差）")
        if item["evidence"]:
            refs = "，".join(f"{e['run_id']}@{e['line']}" for e in item["evidence"])
            lines.append(f"  证据：{item['evidence'][0]['file']}，运行编号@行号：{refs}")
        if item["status"] == "insufficient":
            lines.append(f"  已有 {item['completed_n']} 个预期种子标记完成。")
        for note in advice(item):
            lines.append("  " + note)
    for old in r.get("comparison", {}).get("removed", []):
        lines.append(f"本次未见原行：{old['row']}（上次：{STATUS[old['status']]}）。请核对改名或删除。")
    workers = receipt.get("receipts", [receipt])
    if workers:
        n = sum(w["worker"]["active_after_cleanup"] for w in workers)
        lines.append(f"  ARIS 已退出；核查进程 {len(workers)} 个，剩余 {n}。")
    return "\n".join(lines)
