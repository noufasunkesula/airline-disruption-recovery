"""Solutions-architect diagrams for the airline disruption recovery platform.

Official AWS Architecture Icons (draw.io `mxgraph.aws4`, AWS category colours) and AWS group frames. Every AWS icon
is labelled with its role and the Terraform address that creates it. Logic lives in tinted panels (guard = maroon,
fail-safe = red, approved = green, decision = amber); numbered steps match the legend at the bottom of each page.

Run:    python -I diagrams/gen_diagrams.py        -> diagrams/architecture.drawio (4 pages)
Export: python -I diagrams/export_png.py          -> diagrams/png/*.png (2x)
"""
import html
import itertools
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent / "architecture.drawio"
ROOT = pathlib.Path(__file__).resolve().parent.parent
RES = ROOT / "results" / "summary.json"
ADV = ROOT / "results" / "advisory_eval.json"
_ids = itertools.count(2)

BG, TXT, SUB, DIM = "#1A1C21", "#ECEEF1", "#B3B9C2", "#8A919C"
FONT = "fontFamily=Helvetica;"
P_RISK = ("#3A1E2D", "#B4316C")
P_DENY = ("#4A2427", "#C9414B")
P_OK = ("#1E3A25", "#3FA45B")
P_DECIDE = ("#3E3514", "#C9A227")
P_NEUTRAL = ("#252931", "#59616E")
P_AI = ("#2A2542", "#8B78E6")
COMPUTE, APPINT, STORAGE, DB, SEC, ML, MGMT, DEVTOOLS, GENERIC = (
    "#ED7100", "#E7157B", "#7AA116", "#C925D1", "#DD344C", "#01A88D", "#E7157B", "#C925D1", "#D5DAE1")
E, E_OK, E_RED, E_AI, E_CI, E_EVT = "#C3C9D2", "#4CBB6C", "#E35D6A", "#A08BF5", "#F0A030", "#2CC5B5"


def esc(s):
    return html.escape(s, quote=True)


def lbl(name, *lines, tf=None):
    out = f"<b>{name}</b>"
    for ln in lines:
        out += f"<br><span style='color:{SUB}'>{ln}</span>"
    if tf:
        out += f"<br><i style='color:{DIM}'>{tf}</i>"
    return out


class Page:
    def __init__(self, name, w=1920, h=1080):
        self.name, self.w, self.h, self.cells = name, w, h, []

    def _v(self, style, value, x, y, w, h):
        cid = f"c{next(_ids)}"
        self.cells.append(f'<mxCell id="{cid}" value="{esc(value)}" style="{style}" vertex="1" parent="1">'
                          f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
        return cid

    def icon(self, shape, x, y, color, label="", size=52, svc=True, right=False):
        look = (f"fillColor={color};strokeColor=#ffffff;shape=mxgraph.aws4.resourceIcon;resIcon=mxgraph.aws4.{shape};"
                if svc else f"fillColor={color};strokeColor=none;shape=mxgraph.aws4.{shape};pointerEvents=1;")
        pos = ("labelPosition=right;verticalLabelPosition=middle;align=left;verticalAlign=middle;spacingLeft=8;"
               if right else "verticalLabelPosition=bottom;verticalAlign=top;align=center;")
        style = (f"{FONT}sketch=0;outlineConnect=0;gradientColor=none;dashed=0;html=1;aspect=fixed;{look}{pos}"
                 f"fontSize=11;fontColor={TXT};whiteSpace=nowrap;labelBackgroundColor=none;")
        return self._v(style, label, x, y, size, size)

    def group(self, kind, label, x, y, w, h, stroke, font, dashed=False):
        style = (f"{FONT}points=[];outlineConnect=0;gradientColor=none;html=1;whiteSpace=wrap;fontSize=13;fontStyle=1;"
                 f"container=0;pointerEvents=0;collapsible=0;recursiveResize=0;shape=mxgraph.aws4.group;"
                 f"grIcon=mxgraph.aws4.{kind};strokeColor={stroke};fillColor=none;verticalAlign=top;align=left;"
                 f"spacingLeft=30;fontColor={font};{'dashed=1;dashPattern=6 4;' if dashed else 'dashed=0;'}")
        return self._v(style, label, x, y, w, h)

    def box(self, label, x, y, w, h, stroke="#5E6672", dashed=True, font=DIM, size=12, valign="bottom", align="center"):
        style = (f"{FONT}rounded=1;arcSize=3;absoluteArcSize=1;html=1;whiteSpace=wrap;fillColor=none;"
                 f"strokeColor={stroke};{'dashed=1;dashPattern=4 4;' if dashed else ''}verticalAlign={valign};"
                 f"align={align};spacingLeft=14;spacingBottom=8;spacingTop=8;fontSize={size};fontStyle=1;fontColor={font};")
        return self._v(style, label, x, y, w, h)

    def panel(self, body, x, y, w, h, colors=P_NEUTRAL, size=11.5, align="left", valign="top"):
        fill, stroke = colors
        style = (f"{FONT}rounded=1;arcSize=6;absoluteArcSize=1;html=1;whiteSpace=wrap;fillColor={fill};"
                 f"strokeColor={stroke};strokeWidth=1.2;align={align};verticalAlign={valign};spacingLeft=12;"
                 f"spacingBottom=8;spacingRight=10;spacingTop=8;fontSize={size};fontColor={TXT};")
        return self._v(style, body, x, y, w, h)

    def diamond(self, body, x, y, w=128, h=112):
        fill, stroke = P_DECIDE
        style = (f"{FONT}rhombus;html=1;whiteSpace=wrap;fillColor={fill};strokeColor={stroke};strokeWidth=1.4;"
                 f"fontSize=11.5;fontStyle=1;fontColor={TXT};align=center;verticalAlign=middle;")
        return self._v(style, body, x, y, w, h)

    def dot(self, x, y, color=TXT, r=8):
        return self._v(f"ellipse;html=1;fillColor={color};strokeColor=none;", "", x - r / 2, y - r / 2, r, r)

    def text(self, t, x, y, w, h, size=12, color=TXT, bold=False, align="left", italic=False):
        style = (f"{FONT}text;html=1;whiteSpace=wrap;strokeColor=none;fillColor=none;align={align};verticalAlign=top;"
                 f"fontSize={size};fontColor={color};fontStyle={(1 if bold else 0) + (2 if italic else 0)};")
        return self._v(style, t, x, y, w, h)

    def anchor(self, x, y):
        return self._v("shape=point;html=1;fillColor=none;strokeColor=none;", "", x, y, 1, 1)

    def edge(self, a, b, color=E, label="", dashed=False, width=1.6, exit=None, entry=None, pts=None, both=False,
             lc=None, straight=False, arrow=True):
        style = (f"{FONT}{'edgeStyle=none;' if straight else 'edgeStyle=orthogonalEdgeStyle;'}rounded=1;arcSize=10;"
                 f"html=1;{'endArrow=blockThin;endFill=1;' if arrow else 'endArrow=none;'}endSize=6;"
                 f"strokeColor={color};strokeWidth={width};fontSize=11;fontColor={lc or color};"
                 f"labelBackgroundColor={BG};{'dashed=1;dashPattern=5 4;' if dashed else ''}"
                 f"{'startArrow=blockThin;startFill=1;startSize=6;' if both else ''}")
        if exit:
            style += f"exitX={exit[0]};exitY={exit[1]};exitDx=0;exitDy=0;exitPerimeter=0;"
        if entry:
            style += f"entryX={entry[0]};entryY={entry[1]};entryDx=0;entryDy=0;entryPerimeter=0;"
        geo = '<mxGeometry relative="1" as="geometry">'
        if pts:
            geo += '<Array as="points">' + "".join(f'<mxPoint x="{px}" y="{py}"/>' for px, py in pts) + "</Array>"
        geo += "</mxGeometry>"
        cid = f"c{next(_ids)}"
        self.cells.append(f'<mxCell id="{cid}" value="{esc(label)}" style="{style}" edge="1" parent="1" '
                          f'source="{a}" target="{b}">{geo}</mxCell>')
        return cid

    def header(self, title, sub):
        self.text(title, 40, 26, self.w - 80, 32, size=22, bold=True)
        self.text(sub, 40, 60, self.w - 80, 22, size=12.5)

    def legend(self, title, steps, x, y, w, h, foot=None):
        body = f"<b style='font-size:13px'>{title}</b><br><br>" + "<br>".join(steps)
        if foot:
            body += f"<br><br>{foot}"
        style = (f"{FONT}rounded=1;arcSize=12;absoluteArcSize=1;html=1;whiteSpace=wrap;fillColor=#20242B;"
                 f"strokeColor=#59616E;align=left;verticalAlign=top;spacingLeft=18;spacingTop=12;spacingRight=18;"
                 f"fontSize=11.5;fontColor={TXT};")
        return self._v(style, body, x, y, w, h)

    def xml(self):
        return (f'<diagram name="{esc(self.name)}" id="p{next(_ids)}">'
                f'<mxGraphModel dx="1600" dy="900" grid="0" gridSize="10" guides="1" tooltips="1" connect="1" '
                f'arrows="1" fold="1" page="1" pageScale="1" pageWidth="{self.w}" pageHeight="{self.h}" '
                f'background="{BG}" math="0" shadow="0"><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                f'{"".join(self.cells)}</root></mxGraphModel></diagram>')


S = json.loads(RES.read_text()) if RES.exists() else None
A = json.loads(ADV.read_text())["apac.amazon.nova-lite-v1:0"] if ADV.exists() else None


def pct(x):
    return f"{x * 100:.1f}%"


# =========================================================================
# 1. Reference architecture
# =========================================================================
def architecture():
    p = Page("irops-architecture", 1920, 1560)
    p.header("AI Airline Disruption Recovery on AWS: re-plan aircraft, crews and passengers every operating hour",
             "<b>2,500 flights/day · 925 aircraft · 1,855 crews · 2.7 M passengers</b> replayed through the real Jan 2026 "
             "winter storm  |  time-space <b>MILP</b> + crew <b>CP-SAT</b> with feedback cuts · <b>6-check plan guard</b> · "
             "Nova advisory parser behind a validator · <b>guard-railed ops copilot</b>  |  fully serverless")

    p.box("Actors &amp; inputs", 40, 150, 196, 1150, valign="top")
    bts = p.icon("internet_alt2", 112, 200, GENERIC, lbl("US DOT / BTS", "on-time records", "real tails, times,", "cancels"),
                 svc=False)
    occ = p.icon("users", 112, 1000, GENERIC, lbl("Ops controllers", "“why was CA1754", "cancelled?”"), svc=False)
    gh = p.icon("client", 112, 1200, GENERIC, lbl("GitHub Actions", "5 gates · OIDC"), svc=False)

    p.group("group_aws_cloud_alt", "AWS Cloud  ·  personal account (allowed_account_ids pinned in Terraform)",
            260, 110, 1420, 1210, "#AAB3C0", TXT)
    p.group("group_region", "Region ap-south-1", 280, 148, 1380, 1154, "#14A3A6", "#36C2C4", dashed=True)

    # ---------- row A: ATC advisory pipeline ----------
    p.box("① ATC advisory pipeline (event-driven)", 300, 176, 1340, 196, valign="top", font=SUB, align="left")
    sch_a = p.icon("eventbridge", 330, 232, APPINT, lbl("Scheduler", "every twin hour", tf="aws_scheduler_schedule.feed"))
    feed = p.icon("lambda", 480, 232, COMPUTE, lbl("Feed", "advisories from", "measured capacity", tf="fn[\"feed\"]"))
    bus = p.icon("eventbridge", 630, 232, APPINT, lbl("Ops event bus", "AtcAdvisory", tf="aws_cloudwatch_event_bus.ops"))
    advl = p.icon("lambda", 780, 232, COMPUTE, lbl("Advisory", "parse + validate", tf="fn[\"advisory\"]"))
    ev = (f"<b>{A['accepted_correct']}/{A['valid']}</b> exact · <b>{A['accepted_wrong']}</b> wrong accepted · "
          f"<b>{A['rejected_malformed']}/{A['malformed']}</b> malformed blocked" if A else "")
    llm = p.panel("<b>② Guardrail → Nova Lite → validator</b><br>"
                  "• Bedrock Guardrail: PROMPT_ATTACK filter<br>"
                  "• Nova extracts raw fields (DDHHMM as written)<br>"
                  "• <b>code</b> resolves dates from receipt time<br>"
                  "• validator: airport, window, rate ≤ peak, GS = 0<br>"
                  f"<i style='color:#C7B9FF'>{ev}</i>", 890, 192, 340, 168, P_AI)
    dec_a = p.diamond("Valid?", 1262, 222, 104, 96)
    sqs = p.icon("sqs", 1430, 200, APPINT, lbl("Human review", "SQS + DLQ", tf="aws_sqs_queue.review"), right=True)
    ok_a = p.panel("<b><span style='color:#7EE29A'>✔</span> Slot override</b><br>planner forecast", 1410, 290, 170, 58,
                   P_OK, size=11)
    p.edge(sch_a, feed, APPINT, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(feed, bus, APPINT, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(bus, advl, APPINT, "rule", exit=(1, 0.5), entry=(0, 0.5))
    p.edge(advl, llm, E_AI, exit=(1, 0.5), entry=(0, 0.42))
    p.edge(llm, dec_a, E_AI, exit=(1, 0.5), entry=(0, 0.5), pts=[(1246, 276)])
    p.edge(dec_a, sqs, E_RED, "NO", exit=(0.5, 0), entry=(0, 0.5), pts=[(1314, 226)])
    p.edge(dec_a, ok_a, E_OK, "YES", exit=(1, 0.5), entry=(0, 0.5), pts=[(1388, 270), (1388, 319)])

    # ---------- row B: recovery loop ----------
    sch_b = p.icon("eventbridge", 316, 552, APPINT, lbl("Scheduler", "1 exec = 1 twin h", tf="schedule.loop"))
    p.group("group_aws_step_functions_workflow",
            "AWS Step Functions  ·  p3-irops-recovery-loop (Standard)  ·  JSONata  ·  X-Ray  ·  aws_sfn_state_machine.recovery",
            420, 410, 1200, 330, "#E7157B", "#F06BAA")
    p.edge(sch_b, p.anchor(420, 578), APPINT, exit=(1, 0.5))
    tick = p.icon("lambda", 456, 520, COMPUTE, lbl("Tick", "lease + clock"))
    acs = p.icon("lambda", 600, 520, COMPUTE, lbl("Solve aircraft", "time-space MILP", "HiGHS · 3 GB"))
    crs = p.icon("lambda", 760, 520, COMPUTE, lbl("Solve crew", "CP-SAT repair", "keep/swap/reserve/DH"))
    dec_r = p.diamond("Near-term<br>flights<br>uncovered?", 900, 490, 120, 112)
    grd = p.icon("lambda", 1070, 520, COMPUTE, lbl("Plan guard", "6 checks G1–G6"))
    dec_g = p.diamond("Guard<br>approved?", 1200, 494, 110, 104)
    pub = p.icon("lambda", 1380, 520, COMPUTE, lbl("Publish + advance", "board · ledger", "execute 1 h"))
    halt = p.panel("<b style='color:#FF8A94'>✕ Halt (fail-safe)</b><br>twin does not advance; alarm<br>"
                   "<i style='color:#D9A0A6'>any Lambda error (Catch) too</i>", 1350, 636, 250, 84, P_DENY, size=11)
    inside = p.panel("<b>Inside the solvers</b>  <i style='color:" + DIM + "'>irops/aircraft.py · crew.py · guard.py</i><br>"
                     f"• ~2,000 flights × 9 delay copies, 18 h horizon, <b>median {S['optimizer']['plan_seconds_p50']:.1f} s</b> per re-plan<br>"
                     "• airport-hour slot rows from the storm · aircraft positioned for the next wave<br>"
                     "• crews: Part 117-inspired duty, block, rest; reserves on 2 h call-out",
                     440, 628, 560, 96, P_NEUTRAL, size=11)
    p.edge(tick, acs, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(acs, crs, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(crs, dec_r, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(dec_r, acs, "#C9A227", "YES → feedback cuts “not before T” (≤ 3 rounds)", exit=(0.5, 0), entry=(0.5, 0),
           pts=[(960, 462), (626, 462)], lc="#E8CF6A")
    p.edge(dec_r, grd, E, "NO", exit=(1, 0.5), entry=(0, 0.5))
    p.edge(grd, dec_g, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(dec_g, pub, E_OK, "YES", exit=(1, 0.5), entry=(0, 0.5))
    p.edge(dec_g, halt, E_RED, "NO", exit=(0.5, 1), entry=(0, 0.5), pts=[(1255, 678)])

    # ---------- row C: data + observability ----------
    p.icon("key_management_service", 320, 790, SEC, lbl("AWS KMS", "one CMK, rotation", tf="aws_kms_key.irops"), right=True)
    s3 = p.icon("s3", 600, 790, STORAGE, lbl("Amazon S3", "twin state · plans", "SHA-256 ledger", tf="aws_s3_bucket.data"),
                right=True)
    p.box("⑥ Observability", 860, 762, 500, 130, valign="top")
    p.icon("cloudwatch_2", 900, 800, MGMT, lbl("CloudWatch", "ops-control board"), size=44)
    p.icon("alarm", 1060, 800, MGMT, lbl("5 alarms", "guard · uncovered ·", "solver · loop · review"), size=44, svc=False)
    p.icon("xray", 1240, 800, DEVTOOLS, lbl("X-Ray", "every state"), size=44)
    ddb = p.icon("dynamodb", 1430, 790, DB, lbl("DynamoDB", "clock · lease · board", "KPIs · advisories",
                                               tf="aws_dynamodb_table.ops"), right=True)
    p.edge(p.anchor(626, 740), s3, E, "pickled state + plans", exit=None, entry=(0.5, 0), lc=SUB)
    p.edge(p.anchor(1445, 740), ddb, E, entry=(0.3, 0))
    p.edge(ok_a, ddb, E_OK, "ADVISORY items", dashed=True, exit=(1, 0.5), entry=(0.8, 0),
           pts=[(1640, 319), (1640, 764), (1471, 764)], lc=E_OK)

    # ---------- row D: copilot + what-if ----------
    p.box("⑤ Ops copilot + what-if (read side, IAM-authorised)", 300, 930, 1340, 210, valign="top", font=SUB, align="left")
    apigw = p.icon("api_gateway", 400, 1000, APPINT, lbl("HTTP API", "AWS_IAM (SigV4)", tf="aws_apigatewayv2_api.ops"))
    apil = p.icon("lambda", 560, 1000, COMPUTE, lbl("API + copilot", "4 tools", tf="fn[\"api\"]"))
    brk = p.icon("bedrock", 720, 1000, ML, lbl("Bedrock", "Nova Lite · Converse", "tool use · temp 0"))
    gr_p = p.panel("<b>Guardrail</b>  <i style='color:#C7A0B5'>aws_bedrock_guardrail.ops</i><br>"
            "DENY: bypass duty/rest/capacity/guard<br>PROMPT_ATTACK · MISCONDUCT filters<br>"
            "<i style='color:#E0B5C9'>answers only from tool results</i>", 850, 966, 290, 104, P_RISK, size=11)
    p.group("group_aws_step_functions_workflow", "What-if fan-out (Express, sync)", 1180, 962, 440, 150, "#E7157B",
            "#F06BAA")
    wi = p.icon("lambda", 1220, 1004, COMPUTE, lbl("What-if × 4", "re-plan from live", "state in parallel"), right=True)
    p.text("Map state · e.g. “DFW at 50% / 100% / 150% of forecast slots” → cancellations, uncovered, cost",
           1400, 1004, 210, 90, size=11, color=SUB, italic=True)
    p.edge(occ, apigw, E_AI, "ask", exit=(1, 0.5), entry=(0, 0.5), lc=TXT)
    p.edge(apigw, apil, E_AI, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(apil, brk, E_AI, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(brk, gr_p, E_AI, exit=(1, 0.5), entry=(0, 0.33))
    p.edge(apil, wi, E_AI, "run_whatif", exit=(0.5, 1), entry=(0.5, 1), pts=[(586, 1128), (1246, 1128)], lc=E_AI)
    p.edge(apil, ddb, E_AI, "get_flight · get_kpis", dashed=True, exit=(0.5, 0), entry=(0.5, 1),
           pts=[(586, 908), (1456, 908)], lc=E_AI)

    # ---------- row E: supply chain ----------
    p.box("⑦ Keyless supply chain", 300, 1170, 900, 120, valign="top")
    iam = p.icon("identity_and_access_management", 420, 1196, SEC, lbl("IAM OIDC role", "repo + main only",
                                                                     tf="aws_iam_role.ci"))
    ecr = p.icon("ecr", 700, 1196, COMPUTE, lbl("Amazon ECR", "immutable SHA tags", tf="aws_ecr_repository.engine"))
    p.icon("s3", 980, 1196, STORAGE, lbl("TF state", "native lockfile", tf="aws_s3_bucket.state"))
    p.edge(gh, iam, E_CI, "OIDC", exit=(1, 0.5), entry=(0, 0.5), lc=E_CI)
    p.edge(iam, ecr, E_CI, "push image", exit=(1, 0.5), entry=(0, 0.5), lc=E_CI)
    p.text("one arm64 image → 10 Lambdas · least-privilege loop/read roles · TLS-only bucket · tags everywhere",
           1230, 1200, 420, 60, size=11, color=DIM, italic=True)
    p.edge(bts, p.anchor(300, 226), E, "anonymised schedule", exit=(1, 0.5), lc=SUB)

    o, lg = (S or {}).get("optimizer", {}), (S or {}).get("legacy", {})
    foot = ""
    if o:
        foot = (f"<b>Storm replay, same twin:</b> on-time {pct(lg['otp15'])} → <b>{pct(o['otp15'])}</b> · passengers "
                f"disrupted {lg['pax_disrupted'] / 1e3:,.0f}k → <b>{o['pax_disrupted'] / 1e3:,.0f}k</b> · "
                f"disruption cost <b>−${(lg['disruption_cost_usd'] - o['disruption_cost_usd']) / 1e6:,.0f}M</b> vs. "
                "reactive recovery.   <b>Cost:</b> ≈ $1 for a demo session, ≈ $0 idle (no NAT, no load balancer, "
                "no always-on compute).")
    p.legend("How the flow works", [
        "① Each twin hour the feed publishes ATC advisories (ground stops, delay programmes) built from the airport "
        "throughput the storm really allowed, onto the ops event bus.",
        "② A Lambda screens each one with a Bedrock Guardrail, has <b>Nova Lite</b> extract it, resolves the times in "
        "code and validates every field. Valid → slot override for the planner. Invalid → human review queue.",
        "③ The recovery loop solves the <b>aircraft MILP</b> (delay, cancel, swap, position for tomorrow), then the "
        "<b>crew CP-SAT</b>. Flights no legal crew can reach go back to the MILP as cuts, up to three rounds.",
        "④ The <b>plan guard</b> re-checks continuity, crew legality, slots, early or over-long delays and crewless "
        "flights. Approved → publish to the board and ledger, then execute one hour. Rejected → Halt.",
        "⑤ Controllers ask the copilot. It answers only from tools (flight, KPIs, advisories) and can fan out what-if "
        "re-plans; it can never change the plan.   ⑥ Dashboard, 5 alarms, X-Ray.   ⑦ OIDC CI, no access keys.",
    ], 40, 1340, 1840, 192, foot=foot)
    return p


# =========================================================================
# 2. Recovery loop
# =========================================================================
def loop_page():
    p = Page("irops-recovery-loop", 1920, 1080)
    p.header("One operating hour: how a recovery plan earns the right to move 925 aircraft and 1,855 crews",
             "<b>One Step Functions execution per twin hour</b>  |  aircraft and crew are solved together through feedback "
             "cuts  |  nothing is released unless all six guard checks pass  |  any error → <b>Halt</b>")
    p.group("group_aws_step_functions_workflow", "p3-irops-recovery-loop  ·  aws_sfn_state_machine.recovery", 40, 104,
            1840, 222, "#E7157B", "#F06BAA")
    xs = [110, 380, 650, 900, 1150, 1400]
    tick = p.icon("lambda", xs[0], 196, COMPUTE, lbl("Tick", "lease · clock"))
    ac = p.icon("lambda", xs[1], 196, COMPUTE, lbl("SolveAircraft", "MILP · 3 GB · 300 s"))
    cr = p.icon("lambda", xs[2], 196, COMPUTE, lbl("SolveCrew", "CP-SAT · 8 workers"))
    d1 = p.diamond("AnotherRound<br><span style='font-weight:normal;font-size:10px'>Choice</span>", xs[3] - 34, 166,
                   128, 112)
    gd = p.icon("lambda", xs[4], 196, COMPUTE, lbl("PlanGuard", "G1–G6"))
    d2 = p.diamond("GuardApproved<br><span style='font-weight:normal;font-size:10px'>Choice</span>", xs[5] - 34, 166,
                   128, 112)
    pub = p.icon("lambda", 1640, 150, COMPUTE, lbl("PublishAndAdvance"), size=46)
    halt = p.panel("<b style='color:#FF8A94'>✕ Halt</b> · alarm", 1600, 250, 230, 46, P_DENY, size=11.5)
    p.edge(tick, ac, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(ac, cr, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(cr, d1, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(d1, ac, "#C9A227", "uncovered soon → cuts", exit=(0.5, 0), entry=(0.5, 0), pts=[(930, 140), (406, 140)],
           lc="#E8CF6A")
    p.edge(d1, gd, E, "no", exit=(1, 0.5), entry=(0, 0.5))
    p.edge(gd, d2, E, exit=(1, 0.5), entry=(0, 0.5))
    p.edge(d2, pub, E_OK, "approved", exit=(1, 0.5), entry=(0, 0.5), pts=[(1580, 222), (1580, 173)])
    p.edge(d2, halt, E_RED, "rejected", exit=(0.5, 1), entry=(0, 0.5), pts=[(1430, 273)])

    cols = [
        ("① Snapshot", "Tick", P_NEUTRAL, [
            "<b>Lease in DynamoDB</b>", "conditional write: one loop at a time", "",
            "<b>Twin state from S3</b>", "aircraft · crews · slots · flights", "",
            "<b>Planner capacity</b>", "validated advisories, else forecast"]),
        ("② Aircraft MILP", "SolveAircraft", P_NEUTRAL, [
            "<b>Time-space network</b>", "flow per fleet over airport-time nodes", "",
            "<b>9 delay copies per flight</b>", "0 … 360 min, or cancel", "",
            "<b>Slots per airport-hour</b>", "deps + arrs ≤ forecast", "",
            "<b>Position for tomorrow</b>", "shortfall priced at $25k/aircraft"]),
        ("③ Crew CP-SAT", "SolveCrew", P_NEUTRAL, [
            "<b>Keep</b> crews on their own legs", "until a leg breaks a rule", "",
            "<b>Repair pieces</b> with", "free crews · deadheads · reserves", "",
            "<b>Legal by construction</b>", "FDP table · 9 h block · 10 h rest", "",
            "<b>Cuts back to ②</b>", "“not before T” or “cancel”"]),
        ("④ Plan guard", "PlanGuard", P_RISK, [
            "<b>G1</b> aircraft continuity + turn", "<b>G2</b> crew duty · block · rest", "",
            "<b>G3</b> airport slots", "<b>G4</b> no early departures", "",
            "<b>G5</b> delay ≤ 6 h", "<b>G6</b> every flight has a crew", "",
            "fail → flight <b>held</b> an hour", "&gt; 10% fail → <b>Halt</b> the loop"]),
        ("⑤ Publish + advance", "PublishAndAdvance", P_OK, [
            "<b>Board</b> in DynamoDB", "status · plan · crew · reason", "",
            "<b>Hash-chained ledger</b>", "plan digest + prev hash in S3", "",
            "<b>Execute one hour</b>", "true slots · aircraft · crew", "",
            "<b>Metrics + event</b>", "PlanPublished on the bus"]),
    ]
    x0, w, gap = 40, 352, 20
    for i, (title, state, colors, lines) in enumerate(cols):
        x = x0 + i * (w + gap)
        body = (f"<b style='font-size:15px'>{title}</b><br><i style='color:{DIM}'>state: {state}</i><br><br>"
                + "<br>".join(f"<span style='font-size:13px'>{ln}</span>" if ln.startswith("<b>")
                              else f"<span style='color:{SUB}'>{ln}</span>" for ln in lines))
        p.panel(body, x, 352, w, 286, colors, size=12)

    p.panel("", 40, 664, 1840, 250, P_DECIDE)
    p.text("<b>STORM REPLAY</b>  ·  real BTS schedule of Carrier A, 22–30 Jan 2026  ·  airport throughput measured from the "
           "other airlines  ·  225 hourly re-plans  ·  same twin, rules and crews for both policies",
           64, 680, 1780, 20, size=12.5, color="#E8CF6A")
    if S:
        o, lg = S["optimizer"], S["legacy"]
        vals = [
            (pct(o["otp15"]), "on-time (≤ 15 min)", f"reactive recovery {pct(lg['otp15'])}"),
            (f"−{(1 - o['pax_disrupted'] / lg['pax_disrupted']) * 100:.0f}%", "passengers disrupted",
             f"{lg['pax_disrupted'] / 1e3:,.0f}k → {o['pax_disrupted'] / 1e3:,.0f}k"),
            (f"−${(lg['disruption_cost_usd'] - o['disruption_cost_usd']) / 1e6:,.0f}M", "disruption cost",
             "cancel + delay + stranded"),
            (pct(o["storm_cancel_rate"]), "storm-day cancellations", f"reactive {pct(lg['storm_cancel_rate'])}"),
            (f"{o['plan_seconds_p50']:.1f} s", "median re-plan", f"p95 {o['plan_seconds_p95']:.1f} s · 0 illegal flights flown"),
        ]
        kw = 1840 / len(vals)
        for i, (v, l1, l2) in enumerate(vals):
            x = 40 + i * kw
            p.text(v, x, 720, kw, 64, size=44, bold=True, color="#FACC15" if i == 0 else TXT, align="center")
            p.text(l1, x, 790, kw, 20, size=14, bold=True, align="center")
            p.text(l2, x, 814, kw, 20, size=11.5, color=SUB, align="center")
    p.text("Airport throughput sets a floor on storm-day cancellations, so the gain is in what happens around it: the "
           "network plan cancels the right flights, keeps aircraft and crews where the next wave needs them, and the "
           "flights it does operate stay on time.", 64, 856, 1790, 40, size=11.5, color=SUB, italic=True)
    p.legend("How one hour is decided", [
        "① Tick takes the lease and reads the clock.   ② The MILP proposes departures, delays, cancellations and tails."
        "   ③ CP-SAT crews it; flights nobody can legally reach go back as cuts and the MILP re-solves.",
        "④ The guard re-checks the final plan from scratch with the same rules the executor uses.   ⑤ Approved plans are "
        "published and the twin executes one hour against the true airport throughput.",
    ], 40, 940, 1840, 104)
    return p


# =========================================================================
# 3. The recovery model
# =========================================================================
def model_page():
    p = Page("irops-recovery-model", 1920, 1120)
    p.header("Inside the recovery model: aircraft as flows in time, crews as legal duties, passengers as paths",
             "<b>Why legacy recovery melts down:</b> each flight, tail and crew is fixed one at a time, so a slot lost at "
             "one hub strands aircraft and times out crews at the next  |  <b>this model</b> decides all of them together")

    # --- time-space network sketch ---
    p.box("① Aircraft: time-space network MILP (one fleet)", 40, 110, 1060, 560, valign="top", font=SUB)
    lanes = {"DFW": 200, "CLT": 360, "ORD": 520}
    x0, x1 = 140, 1040
    for ap, y in lanes.items():
        p.text(f"<b>{ap}</b>", 60, y - 10, 70, 20, size=13)
        a, b = p.anchor(x0, y), p.anchor(x1, y)
        p.edge(a, b, "#59616E", straight=True, width=2)
    p.text("time →", 960, 532, 80, 20, size=11, color=DIM, italic=True)
    nodes = {}
    for key, (x, ap) in {"d1": (200, "DFW"), "c1": (420, "CLT"), "c2": (520, "CLT"), "o1": (700, "ORD"),
                         "o2": (820, "ORD"), "d2": (980, "DFW"), "c3": (640, "CLT"), "d3": (330, "DFW")}.items():
        nodes[key] = p.dot(x, lanes[ap], TXT, 10)
    p.edge(nodes["d1"], nodes["c1"], E_OK, "flight copy d = 0", straight=True, width=2.2, lc=E_OK)
    p.edge(nodes["d3"], nodes["c3"], "#C9A227", "same flight, d = +90", straight=True, dashed=True, width=1.6,
           lc="#E8CF6A")
    p.edge(nodes["c2"], nodes["o1"], E_OK, "", straight=True, width=2.2)
    p.edge(nodes["o2"], nodes["d2"], E_RED, "", straight=True, dashed=True, width=1.6)
    p.text("cancelled: x = 0<br>(pays the cancel cost)", 880, 420, 160, 40, size=11, color=E_RED)
    p.text("ground arcs = aircraft waiting", 450, lanes["CLT"] + 8, 220, 20, size=11, color=SUB, italic=True)
    p.panel("<b>Decisions</b> x[f,d] ∈ {0,1}: fly flight f with delay d, or cancel<br>"
            "<b>Flow</b> conservation at every (fleet, airport, time) node; supply = where each tail is now<br>"
            "<b>Slots</b> Σ departures + arrivals at (airport, hour) ≤ forecast slots<br>"
            "<b>Position</b> aircraft at each station at horizon end ≥ tomorrow's first wave (else $25k)<br>"
            "<b>Objective</b> pax-minutes × $0.85 + aircraft-minutes × $75 + cancel $4k + $350/pax",
            60, 560, 1020, 96, P_NEUTRAL, size=12)

    # --- crew + pax ---
    p.panel("<b style='font-size:14px'>② Crew: CP-SAT over legal duty pieces</b><br><br>"
            "<b>Keep</b> each crew on its own flights at their new times; the first leg that breaks position, "
            "connection (30 min), FDP (Part 117 table by report hour and legs), 9 h block or 10 h rest ends its chain.<br><br>"
            "<b>Pieces</b> uncovered legs chained along the tail, cut to be duty-legal from a fresh report.<br><br>"
            "<b>Assign</b> y[c,p]: free crew at the station · crew deadheading in on an operated flight · reserve on 2 h "
            "call-out. Up to two compatible pieces per crew; incompatible pairs forbidden.<br><br>"
            "<b>Feedback</b> a piece nobody can fly returns <i>“not before T”</i> (earliest legal crew) or <i>cancel</i> "
            "to the MILP.", 1130, 110, 750, 300, P_NEUTRAL, size=13.5)
    p.panel("<b style='font-size:14px'>③ Passengers: re-accommodation MILP</b><br><br>"
            "Disrupted = leg cancelled or connection &lt; 40 min. Each hour, in the order they were disrupted, groups are "
            "re-booked on direct or one-stop paths through the hubs within 48 h, under the real spare seats left on "
            "operated flights. Unplaced passengers are stranded (refund + care).<br><br>"
            "<i style='color:" + SUB + "'>Same rebooker for every policy, so the difference comes from the flight plan.</i>",
            1130, 430, 750, 240, P_NEUTRAL, size=13.5)

    # --- data honesty band ---
    p.panel("<b style='font-size:14px'>④ What is real, what is modelled</b><br><br>"
            "<b>Real</b> (US DOT BTS on-time file, Jan 2026): every Carrier A flight with its tail, scheduled times and "
            "actual cancellations; hourly movements of all other airlines at every airport.<br>"
            "<b>Measured, not assumed</b>: airport throughput during the storm comes from the <b>other airlines</b> at "
            "the same airport, so the benchmark never rewards Carrier A for its own cancellations.<br>"
            "<b>Modelled</b>: crew pairings (built legal from the schedule), passenger itineraries (85% load, 35% "
            "connecting at hubs), fleet types and seats, costs (US DOT value of time).<br>"
            "<b>Anonymised</b>: tails hashed, flight numbers re-issued, the carrier is never named.",
            40, 696, 1060, 230, P_DECIDE, size=13.5)
    lg, o = (S or {}).get("legacy", {}), (S or {}).get("optimizer", {})
    act = (S or {}).get("actual_carrier_a", {})
    days = ["2026-01-24", "2026-01-25", "2026-01-26", "2026-01-27", "2026-01-28"]
    rows = "".join(
        f"<tr><td>{d[5:]}</td><td align='right'>{act['by_day'][d]['cancel_rate'] * 100:.0f}%</td>"
        f"<td align='right'>{lg['by_day'][d]['cancel_rate'] * 100:.0f}%</td>"
        f"<td align='right'><b>{o['by_day'][d]['cancel_rate'] * 100:.0f}%</b></td></tr>" for d in days) if o else ""
    p.panel("<b style='font-size:14px'>⑤ Cancellations by day</b><br><br>"
            "<table style='font-size:12.5px;color:#ECEEF1' cellpadding='3'><tr><td><b>date</b></td><td><b>real</b></td>"
            "<td><b>reactive (twin)</b></td><td><b>optimiser (twin)</b></td></tr>" + rows + "</table><br>"
            f"<i style='color:{SUB}'>The twin cannot see everything that went wrong on the real day (crews out of "
            "contact, de-icing, ground staff), so both twin policies beat reality. Compare the two twin columns.</i>",
            1130, 696, 750, 230, P_OK, size=12)
    p.legend("Reading this page", [
        "① Aircraft are a flow: each flight has copies at different delays, and slots bind at every airport-hour.   "
        "② Crew legality is enforced by construction, and checked again by the guard.   ③ Passengers are scored on "
        "the realised schedule.   ④ ⑤ The benchmark is honest about what is measured and what is modelled.",
    ], 40, 950, 1840, 86)
    return p


# =========================================================================
# 4. Delivery
# =========================================================================
def delivery():
    p = Page("irops-delivery", 1920, 1150)
    p.header("Keyless delivery: five security gates, OIDC into AWS, Terraform for everything",
             "<b>No access keys exist</b>: GitHub assumes a scoped IAM role through OIDC  |  every change passes code, "
             "IaC, image and secret gates  |  two Terraform stacks, state in S3 with native locking")
    p.box("① Engineer", 40, 110, 180, 300)
    dev = p.icon("users", 104, 182, GENERIC, lbl("Engineer", "pull request", "→ main"), svc=False)
    p.box("② GitHub Actions  ·  .github/workflows/ci.yaml", 250, 110, 520, 900, stroke="#59616E", dashed=False,
          font=SUB, valign="top")
    gates = [("engine", "ruff · pytest", "11 tests: duty rules, MILP slots, closed airport,<br>guard, parser "
              "validator, no departure without aircraft", P_NEUTRAL),
             ("terraform", "fmt · validate · tflint", "both stacks, pinned providers", P_NEUTRAL),
             ("iac-security", "Checkov · Trivy config", "misconfiguration scan → SARIF", P_RISK),
             ("image", "arm64 build · Trivy image", "fail on CRITICAL · push via OIDC", P_NEUTRAL),
             ("secrets", "gitleaks", "full git history", P_RISK)]
    g = []
    for i, (job, tools, note, col) in enumerate(gates):
        g.append(p.panel(f"<b>job: {job}</b><br><span style='font-size:13px'>{tools}</span><br>"
                         f"<span style='color:{SUB}'>{note}</span>", 280, 160 + i * 166, 460, 96, col, size=12))
    for a, b in zip(g, g[1:], strict=False):
        p.edge(a, b, E, exit=(0.5, 1), entry=(0.5, 0))
    p.edge(dev, g[0], E, "PR", exit=(1, 0.5), entry=(0, 0.5), lc=TXT)
    p.group("group_aws_cloud_alt", "AWS Cloud  ·  personal account (allowed_account_ids pinned)", 810, 110, 1070, 900,
            "#AAB3C0", TXT)
    p.group("group_region", "Region ap-south-1", 830, 148, 1030, 846, "#14A3A6", "#36C2C4", dashed=True)
    p.box("④ Bootstrap stack  ·  infra/bootstrap", 860, 190, 340, 780, valign="top", font=SUB)
    oidc = p.icon("identity_and_access_management", 1004, 250, SEC, lbl("IAM OIDC provider + role",
                  "trust: repo · main only", "permission: ECR push only", tf="aws_iam_role.ci"))
    ecr = p.icon("ecr", 1004, 470, COMPUTE, lbl("Amazon ECR", "immutable tag = commit SHA", "scan on push · keep 5",
                                               tf="aws_ecr_repository.engine"))
    st = p.icon("s3", 1004, 690, STORAGE, lbl("Terraform state", "versioned · encrypted", "S3 native lockfile",
                                            tf="aws_s3_bucket.state"))
    p.box("⑤ Platform stack  ·  infra/platform", 1230, 190, 600, 780, valign="top", font=SUB)
    tf = p.panel("<b>terraform apply</b>  -var image_uri=&lt;ECR image of the merged commit&gt;<br>"
                 f"<span style='color:{SUB}'>provider pinned to allowed_account_ids · default tags on every resource"
                 "</span>", 1256, 230, 548, 62, P_DECIDE)
    icons = [("lambda", "Lambda × 10", "aws_lambda_function.fn", COMPUTE),
             ("step_functions", "Step Functions × 2", "recovery + whatif", APPINT),
             ("eventbridge", "Bus + Scheduler", "ops bus · 2 schedules", APPINT),
             ("dynamodb", "DynamoDB", "aws_dynamodb_table.ops", DB),
             ("s3", "S3 twin + ledger", "aws_s3_bucket.data", STORAGE),
             ("api_gateway", "HTTP API (IAM)", "aws_apigatewayv2_api", APPINT),
             ("bedrock", "Bedrock Guardrail", "aws_bedrock_guardrail", ML),
             ("sqs", "SQS review + DLQ", "aws_sqs_queue", APPINT),
             ("cloudwatch_2", "CloudWatch", "dashboard + 5 alarms", MGMT)]
    for i, (ic, name, tfa, c) in enumerate(icons):
        cx = 1300 + (i % 3) * 185
        cy = 330 + (i // 3) * 136
        p.icon(ic, cx + 40, cy, c, lbl(name, tf=tfa), size=48)
    plat = p.anchor(1530, 322)
    p.panel("<b><span style='color:#7EE29A'>✔</span> Guard rails in code</b><br>KMS on every store, queue, bus and log · "
            "TLS-only bucket policy · public access blocked · separate loop/read roles · 3-day log retention",
            1256, 760, 548, 74, P_OK)
    p.panel("<b>Clean exit</b><br>terraform destroy, then scripts/verify-teardown.sh checks every tagged resource class",
            1256, 852, 548, 74, P_NEUTRAL)
    p.edge(g[3], oidc, E_CI, "merge to main → OIDC", exit=(1, 0.5), entry=(0.5, 0),
           pts=[(790, 706), (790, 226), (1030, 226)], lc=E_CI)
    p.edge(oidc, ecr, E_CI, "push image", exit=(0, 0.5), entry=(0, 0.5), pts=[(944, 276), (944, 496)], lc=E_CI)
    p.edge(ecr, tf, E_CI, "image", exit=(1, 0.5), entry=(0, 0.35), pts=[(1214, 496), (1214, 252)], lc=E_CI)
    p.edge(st, tf, E, "state + lock", exit=(1, 0.5), entry=(0, 0.8), pts=[(1240, 716), (1240, 280)], lc=SUB)
    p.edge(tf, plat, "#C9A227", "apply", exit=(0.5, 1), lc="#E8CF6A")
    p.legend("How delivery works", [
        "① An engineer opens a pull request.   ② Five jobs run: code quality and solver tests, Terraform hygiene, IaC "
        "security (Checkov + Trivy), an arm64 image with a Trivy scan, and gitleaks over the full history.",
        "③ On merge to main, the image job exchanges GitHub's OIDC token for a short-lived role that can only push to "
        "this one ECR repository.   ④ The bootstrap stack owns that trust, the registry and the Terraform state.",
        "⑤ The platform stack deploys the image by tag. The account ID is pinned, so a wrong profile fails before any "
        "change.",
    ], 40, 1030, 1840, 100)
    return p


pages = [architecture(), loop_page(), model_page(), delivery()]
OUT.write_text('<mxfile host="Electron" agent="gen_diagrams.py">' + "".join(pg.xml() for pg in pages) + "</mxfile>",
               encoding="utf-8")
print(f"wrote {OUT} ({len(pages)} pages)")
