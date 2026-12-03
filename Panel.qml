import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui

Panel {
  id: root
  moduleName: "nicola.power-graph"
  ipcTarget: "nicola.power-graph"
  manageIpc: false

  readonly property string binDir: {
    var s = String(Qt.resolvedUrl("bin")).replace(/^file:\/\//, "")
    return s.endsWith("/") ? s.slice(0, -1) : s
  }
  readonly property string dataScript: binDir + "/power-data"
  readonly property string loggerScript: binDir + "/power-logger"
  readonly property var ranges: ["1h", "6h", "24h", "7d"]

  property bool hasPower: true
  property bool hasBattery: true
  property string range: "6h"
  property var live: ({ has_power: true, has_battery: true, mode: "battery", source: "", status: "Unknown", watts: null, signed_watts: null, cpu_w: null, gpu_w: null, gpu_pct: null, voltage_v: null, current_a: null, capacity: null, brightness_pct: null })
  property var summary: ({ avg_w: null, all_avg_w: null, min_w: null, max_w: null, samples: 0, y_max: 15 })
  property var lastSleep: null
  property var points: []
  property int hoverIndex: -1

  readonly property color fg: root.bar ? root.bar.foreground : Commons.Color.foreground
  readonly property color accent: Commons.Color.accent
  readonly property color dim: Qt.rgba(fg.r, fg.g, fg.b, 0.58)
  readonly property color subtleBg: Qt.rgba(fg.r, fg.g, fg.b, 0.05)
  readonly property string fontFamily: root.bar ? root.bar.fontFamily : Style.font.family
  readonly property real openPanelIndicatorWidth: !button.vertical ? button.glyphPaintedWidth : 0
  readonly property var hoveredPoint: (hoverIndex >= 0 && hoverIndex < points.length) ? points[hoverIndex] : null

  Commons.Translations {
    id: strings
    directory: Qt.resolvedUrl("i18n")
  }

  readonly property string barWattsLabel: {
    if (!root.hasPower || live.watts === null || live.watts === undefined) return "—"
    if (root.hasBattery && (live.status === "Full" || live.status === "Not charging")) return strings.t("bar.ac")
    var decimals = live.watts >= 10 ? 0 : 1
    var txt = Commons.I18n.formatNumber(live.watts, decimals) + "W"
    return (root.hasBattery && live.status === "Charging") ? "+" + txt : txt
  }

  function localizedStatus(raw) {
    if (raw === "Discharging") return strings.t("status.discharging")
    if (raw === "Charging") return strings.t("status.charging")
    if (raw === "Desktop") return strings.t("status.desktop")
    if (raw === "Full") return strings.t("status.full")
    if (raw === "Not charging") return strings.t("status.notCharging")
    return strings.t("status.unknown")
  }

  function fmtW(v, decimals) {
    if (v === null || v === undefined || isNaN(v)) return "—"
    return Commons.I18n.formatNumber(Number(v), decimals === undefined ? 2 : decimals) + " W"
  }

  function fmtPct(v) {
    if (v === null || v === undefined || isNaN(v)) return "—"
    return Commons.I18n.formatNumber(Math.round(Number(v))) + "%"
  }

  function parseLiveJson(raw) {
    try {
      var parsed = JSON.parse(raw)
      if (!parsed || !parsed.live) return
      root.live = parsed.live
      root.hasPower = parsed.live.has_power === true
      root.hasBattery = parsed.live.has_battery === true
      if (!root.hasPower && root.opened) Qt.callLater(function() { root.close() })
    } catch (e) {
    }
  }

  function refreshHistory() {
    if (!root.hasPower) return
    if (historyProc.running) historyProc.running = false
    historyProc.command = ["python3", root.dataScript, root.range]
    historyProc.running = true
  }

  function refreshAll() {
    if (!liveProc.running) liveProc.running = true
    if (root.opened) refreshHistory()
  }

  function setRange(nextRange) {
    if (root.range === nextRange) return
    root.range = nextRange
    root.hoverIndex = -1
    if (root.opened) refreshHistory()
  }

  function stepRange(delta) {
    var idx = ranges.indexOf(root.range)
    if (idx < 0) idx = 1
    var nextIdx = Math.max(0, Math.min(ranges.length - 1, idx + delta))
    setRange(ranges[nextIdx])
  }

  function handleHistory(raw) {
    try {
      var parsed = JSON.parse(raw)
      if (parsed.live) {
        root.live = parsed.live
        root.hasPower = parsed.live.has_power === true
        root.hasBattery = parsed.live.has_battery === true
      }
      if (parsed.summary) root.summary = parsed.summary
      root.lastSleep = parsed.last_sleep || null
      root.points = Array.isArray(parsed.points) ? parsed.points : []
      if (root.hoverIndex >= root.points.length) root.hoverIndex = -1
      Qt.callLater(function() {
        if (panel.loadedContent && panel.loadedContent.chartCanvas) {
          panel.loadedContent.chartCanvas.requestPaint()
        }
      })
    } catch (e) {
    }
  }

  ShellIpc {
    target: "nicola.power-graph"

    function open() { if (root.hasPower) root.open() }
    function close() { root.close() }
    function show() { if (root.hasPower) root.open() }
    function hide() { root.close() }
    function toggle() { if (root.hasPower) root.toggle() }
    function refresh() { root.refreshAll() }
  }

  onOpenedChanged: {
    if (opened) {
      if (!hasPower) {
        Qt.callLater(function() { root.close() })
        return
      }
      hoverIndex = -1
      refreshHistory()
      Qt.callLater(function() {
        if (panel.loadedContent && panel.loadedContent.chartCanvas) {
          panel.loadedContent.chartCanvas.requestPaint()
        }
      })
    }
  }

  visible: hasPower
  implicitWidth: hasPower ? button.implicitWidth : 0
  implicitHeight: hasPower ? button.implicitHeight : 0

  Process {
    id: loggerProc
    command: ["python3", root.loggerScript]
    running: root.hasPower
  }

  Timer {
    interval: 30000
    running: root.hasPower && !loggerProc.running
    repeat: true
    onTriggered: loggerProc.running = true
  }

  Process {
    id: liveProc
    command: ["python3", root.dataScript, "--live"]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.parseLiveJson(text)
    }
  }

  Process {
    id: historyProc
    command: ["python3", root.dataScript, root.range]
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: root.handleHistory(text)
    }
  }

  Timer {
    interval: 5000
    running: true
    repeat: true
    triggeredOnStart: true
    onTriggered: if (!liveProc.running) liveProc.running = true
  }

  Timer {
    interval: 20000
    running: root.opened && root.hasPower
    repeat: true
    onTriggered: root.refreshHistory()
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\uf0e7"
    labelText: !vertical ? root.barWattsLabel : ""
    slotSize: Style.bar.iconSlot * (!vertical ? 2.5 : 1)
    tooltipText: ""
    onPressed: function(b) {
      if (!root.hasPower) return
      if (b === Qt.RightButton) root.refreshAll()
      else root.toggle()
    }
  }

  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened && root.hasPower
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(480))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight)

    content: PanelKeyCatcher {
      id: keyCatcher
      property alias chartCanvas: chartCanvas
      anchors.fill: parent
      implicitHeight: mainCol.implicitHeight

      onMoveRequested: function(dx, dy) {
        if (dx !== 0) root.stepRange(dx > 0 ? 1 : -1)
      }
      onCloseRequested: root.close()
      onTabRequested: function(direction) { root.switchPanel(direction) }

      Column {
        id: mainCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        spacing: Style.space(12)

        // ---------- Header: live watts + range buttons ----------
        Item {
          width: parent.width
          implicitHeight: Math.max(liveCol.implicitHeight, rangeRow.implicitHeight)

          Column {
            id: liveCol
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(2)

            Text {
              textFormat: Text.PlainText
              text: {
                if (root.live.watts === null || root.live.watts === undefined) return "—"
                var prefix = (root.hasBattery && root.live.status === "Charging") ? "+" : ""
                return prefix + Commons.I18n.formatNumber(root.live.watts, 1) + " W"
              }
              color: (root.hasBattery && root.live.status === "Charging") ? root.accent : root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.displayLarge
              font.bold: true
            }

            Text {
              textFormat: Text.PlainText
              text: {
                if (!root.hasBattery) {
                  var dParts = [String(root.live.source || strings.t("status.desktop")).toUpperCase()]
                  if (root.live.cpu_w !== null && root.live.cpu_w !== undefined) {
                    dParts.push("CPU " + Commons.I18n.formatNumber(root.live.cpu_w, 1) + "W")
                  }
                  if (root.live.gpu_w !== null && root.live.gpu_w !== undefined) {
                    dParts.push("GPU " + Commons.I18n.formatNumber(root.live.gpu_w, 1) + "W")
                  }
                  return dParts.join(" · ")
                }
                var parts = [root.localizedStatus(root.live.status).toUpperCase()]
                if (root.live.capacity !== null && root.live.capacity !== undefined) {
                  parts.push(root.fmtPct(root.live.capacity))
                }
                if (root.live.voltage_v !== null && root.live.voltage_v !== undefined) {
                  parts.push(strings.t("panel.voltage").arg(Commons.I18n.formatNumber(root.live.voltage_v, 1)))
                }
                return parts.join(" · ")
              }
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
              font.bold: true
              font.letterSpacing: 1.0
            }
          }

          Row {
            id: rangeRow
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.space(4)

            Repeater {
              model: root.ranges
              Button {
                required property var modelData
                text: String(modelData)
                fontSize: Style.font.bodySmall
                foreground: root.fg
                accent: root.accent
                fontFamily: root.fontFamily
                horizontalPadding: Style.space(9)
                verticalPadding: Style.space(5)
                bordered: true
                active: root.range === String(modelData)
                onClicked: root.setRange(String(modelData))
              }
            }
          }
        }

        // ---------- Interactive Chart ----------
        Rectangle {
          id: chartCard
          width: parent.width
          height: Style.space(184)
          radius: Style.radius ? Style.radius.md : Style.space(8)
          color: root.subtleBg
          border.width: 1
          border.color: Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.10)
          clip: true

          Canvas {
            id: chartCanvas
            anchors.fill: parent

            readonly property real padL: Style.space(34)
            readonly property real padR: Style.space(10)
            readonly property real padT: Style.space(12)
            readonly property real padB: Style.space(22)

            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()

            Connections {
              target: root
              function onPointsChanged() { chartCanvas.requestPaint() }
              function onHoverIndexChanged() { chartCanvas.requestPaint() }
              function onFgChanged() { chartCanvas.requestPaint() }
              function onAccentChanged() { chartCanvas.requestPaint() }
            }

            onPaint: {
              var ctx = getContext("2d")
              ctx.clearRect(0, 0, width, height)

              var pts = root.points
              var pw = Math.max(10, width - padL - padR)
              var ph = Math.max(10, height - padT - padB)
              var yMax = Math.max(10, Number(root.summary.y_max || 15))

              function xAt(i) {
                if (pts.length <= 1) return padL + pw / 2
                return padL + (i / (pts.length - 1)) * pw
              }

              function yAtW(w) {
                var frac = Math.max(0, Math.min(1, Number(w || 0) / yMax))
                return padT + ph * (1.0 - frac)
              }

              function yAtCap(cap) {
                var frac = Math.max(0, Math.min(1, Number(cap || 0) / 100.0))
                return padT + ph * (1.0 - frac)
              }

              var ticks = [0, yMax / 2, yMax]
              ctx.font = Math.round(Style.font.caption) + "px sans-serif"
              ctx.textAlign = "right"
              ctx.textBaseline = "middle"
              for (var t = 0; t < ticks.length; t++) {
                var gy = yAtW(ticks[t])
                ctx.beginPath()
                ctx.setLineDash(t === 0 ? [] : [3, 4])
                ctx.strokeStyle = Qt.rgba(root.fg.r, root.fg.g, root.fg.b, t === 0 ? 0.18 : 0.10)
                ctx.lineWidth = 1
                ctx.moveTo(padL, gy)
                ctx.lineTo(padL + pw, gy)
                ctx.stroke()
                ctx.setLineDash([])

                ctx.fillStyle = Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.50)
                var labelVal = (ticks[t] % 1 === 0) ? String(ticks[t]) : ticks[t].toFixed(1)
                ctx.fillText(labelVal + "W", padL - Style.space(5), gy)
              }

              if (!pts || pts.length === 0) return

              var segs = []
              var curSeg = []
              for (var i = 0; i < pts.length; i++) {
                if (pts[i].gap && curSeg.length > 0) {
                  segs.push(curSeg)
                  curSeg = []
                }
                curSeg.push(i)
              }
              if (curSeg.length > 0) segs.push(curSeg)

              for (var s = 0; s < segs.length; s++) {
                var seg = segs[s]
                if (seg.length < 2) continue
                ctx.beginPath()
                for (var k = 0; k < seg.length; k++) {
                  var idxU = seg[k]
                  var ux = xAt(idxU)
                  var uy = yAtW(pts[idxU].w_max)
                  if (k === 0) ctx.moveTo(ux, uy)
                  else ctx.lineTo(ux, uy)
                }
                for (var k2 = seg.length - 1; k2 >= 0; k2--) {
                  var idxL = seg[k2]
                  ctx.lineTo(xAt(idxL), yAtW(pts[idxL].w_min))
                }
                ctx.closePath()
                ctx.fillStyle = Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.14)
                ctx.fill()
              }

              for (var s2 = 0; s2 < segs.length; s2++) {
                var sg = segs[s2]
                if (sg.length === 1) {
                  var p0 = sg[0]
                  ctx.beginPath()
                  ctx.arc(xAt(p0), yAtW(pts[p0].w_avg), 2.5, 0, Math.PI * 2)
                  ctx.fillStyle = root.accent
                  ctx.fill()
                  continue
                }

                ctx.beginPath()
                ctx.moveTo(xAt(sg[0]), padT + ph)
                for (var m = 0; m < sg.length; m++) {
                  ctx.lineTo(xAt(sg[m]), yAtW(pts[sg[m]].w_avg))
                }
                ctx.lineTo(xAt(sg[sg.length - 1]), padT + ph)
                ctx.closePath()
                ctx.fillStyle = Qt.rgba(root.accent.r, root.accent.g, root.accent.b, 0.08)
                ctx.fill()

                for (var e = 1; e < sg.length; e++) {
                  var a = sg[e - 1]
                  var b = sg[e]
                  var isChg = pts[a].charging || pts[b].charging
                  ctx.beginPath()
                  ctx.lineWidth = 2
                  ctx.lineCap = "round"
                  if (isChg) {
                    ctx.setLineDash([4, 3])
                    ctx.strokeStyle = Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.70)
                  } else {
                    ctx.setLineDash([])
                    ctx.strokeStyle = root.accent
                  }
                  ctx.moveTo(xAt(a), yAtW(pts[a].w_avg))
                  ctx.lineTo(xAt(b), yAtW(pts[b].w_avg))
                  ctx.stroke()
                }
                ctx.setLineDash([])
              }

              ctx.beginPath()
              ctx.setLineDash([2, 3])
              ctx.strokeStyle = Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.30)
              ctx.lineWidth = 1.2
              var capStarted = false
              for (var c = 0; c < pts.length; c++) {
                if (pts[c].cap === null || pts[c].cap === undefined) {
                  capStarted = false
                  continue
                }
                if (pts[c].gap) capStarted = false
                var cx = xAt(c)
                var cy = yAtCap(pts[c].cap)
                if (!capStarted) {
                  ctx.moveTo(cx, cy)
                  capStarted = true
                } else {
                  ctx.lineTo(cx, cy)
                }
              }
              ctx.stroke()
              ctx.setLineDash([])

              ctx.fillStyle = Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.50)
              ctx.textBaseline = "bottom"
              var labelIndices = pts.length >= 3
                ? [0, Math.floor((pts.length - 1) / 2), pts.length - 1]
                : (pts.length === 2 ? [0, 1] : [0])
              for (var li = 0; li < labelIndices.length; li++) {
                var idxT = labelIndices[li]
                var lx = xAt(idxT)
                if (li === 0) ctx.textAlign = "left"
                else if (li === labelIndices.length - 1) ctx.textAlign = "right"
                else ctx.textAlign = "center"
                ctx.fillText(pts[idxT].label, lx, height - Style.space(4))
              }

              if (root.hoverIndex >= 0 && root.hoverIndex < pts.length) {
                var hi = root.hoverIndex
                var hx = xAt(hi)
                var hy = yAtW(pts[hi].w_avg)

                ctx.beginPath()
                ctx.strokeStyle = Qt.rgba(root.fg.r, root.fg.g, root.fg.b, 0.32)
                ctx.lineWidth = 1
                ctx.moveTo(hx, padT)
                ctx.lineTo(hx, padT + ph)
                ctx.stroke()

                ctx.beginPath()
                ctx.arc(hx, hy, 4, 0, Math.PI * 2)
                ctx.fillStyle = root.accent
                ctx.fill()
                ctx.lineWidth = 1.5
                ctx.strokeStyle = root.fg
                ctx.stroke()
              }
            }
          }

          MouseArea {
            anchors.fill: parent
            hoverEnabled: true
            onPositionChanged: function(mouse) {
              var pts = root.points
              if (!pts || pts.length === 0) {
                root.hoverIndex = -1
                return
              }
              var pw = Math.max(10, chartCanvas.width - chartCanvas.padL - chartCanvas.padR)
              var rel = Math.max(0, Math.min(1, (mouse.x - chartCanvas.padL) / pw))
              var idx = pts.length === 1 ? 0 : Math.round(rel * (pts.length - 1))
              if (idx !== root.hoverIndex) root.hoverIndex = idx
            }
            onExited: root.hoverIndex = -1
          }

          Text {
            visible: !root.points || root.points.length === 0
            anchors.centerIn: parent
            textFormat: Text.PlainText
            text: strings.t("panel.noSamples")
            color: root.dim
            font.family: root.fontFamily
            font.pixelSize: Style.font.bodySmall
          }
        }

        // ---------- Inspector / Hint strip ----------
        Item {
          width: parent.width
          implicitHeight: Style.space(34)

          Column {
            anchors.fill: parent
            spacing: Style.space(2)

            Text {
              width: parent.width
              elide: Text.ElideRight
              textFormat: Text.PlainText
              text: {
                var p = root.hoveredPoint
                if (!p) {
                  if (!root.points || root.points.length === 0) return strings.t("panel.waiting")
                  return strings.t("panel.summary")
                    .arg(root.fmtW(root.summary.avg_w))
                    .arg(root.fmtW(root.summary.min_w))
                    .arg(root.fmtW(root.summary.max_w))
                }
                var capPart = (p.cap !== null && p.cap !== undefined) ? (" · " + root.fmtPct(p.cap)) : ""
                return p.label + " · " + root.localizedStatus(p.status) + capPart
                  + " — " + root.fmtW(p.w_avg)
                  + " (" + Commons.I18n.formatNumber(p.w_min, 1) + "–" + Commons.I18n.formatNumber(p.w_max, 1) + ")"
              }
              color: root.fg
              font.family: root.fontFamily
              font.pixelSize: Style.font.bodySmall
              font.bold: !!root.hoveredPoint
            }

            Text {
              width: parent.width
              elide: Text.ElideRight
              textFormat: Text.PlainText
              text: {
                var p = root.hoveredPoint
                if (!p) return root.hasBattery ? strings.t("panel.hint") : strings.t("panel.hintDesktop")
                var bits = []
                if (p.cpu !== null && p.cpu !== undefined) bits.push(strings.t("panel.cpu").arg(Commons.I18n.formatNumber(Math.round(p.cpu))))
                if (p.gpu !== null && p.gpu !== undefined) bits.push(strings.t("panel.gpu").arg(Commons.I18n.formatNumber(Math.round(p.gpu))))
                if (p.bright !== null && p.bright !== undefined) bits.push(strings.t("panel.bright").arg(Commons.I18n.formatNumber(Math.round(p.bright))))
                if (p.top) bits.push(strings.t("panel.top").arg(p.top))
                return bits.length > 0 ? bits.join(" · ") : strings.t("panel.livePoint")
              }
              color: root.dim
              font.family: root.fontFamily
              font.pixelSize: Style.font.caption
            }
          }
        }

        // ---------- Summary stats ----------
        PanelSeparator {
          foreground: root.fg
        }

        Row {
          width: parent.width
          spacing: Style.space(20)

          Column {
            width: (parent.width - parent.spacing) / 2
            spacing: Style.spacing.labelGap
            InfoPair { label: (root.hasBattery ? strings.t("panel.batteryAvg") : strings.t("panel.avg")).arg(root.range); value: root.fmtW(root.summary.avg_w) }
            InfoPair { label: strings.t("panel.peak").arg(root.range); value: root.fmtW(root.summary.max_w) }
          }

          Column {
            width: (parent.width - parent.spacing) / 2
            spacing: Style.spacing.labelGap
            InfoPair {
              label: root.hasBattery ? strings.t("panel.brightness") : strings.t("panel.source")
              value: root.hasBattery ? root.fmtPct(root.live.brightness_pct) : (root.live.source || "—")
            }
            InfoPair {
              visible: root.hasBattery || root.live.cpu_w !== null || root.live.gpu_w !== null || root.live.brightness_pct !== null || root.live.gpu_pct !== null
              label: {
                if (root.hasBattery) return strings.t("panel.lastSleep")
                if (root.live.cpu_w !== null || root.live.gpu_w !== null) return strings.t("panel.cpuGpu")
                if (root.live.brightness_pct !== null) return strings.t("panel.brightness")
                return "GPU"
              }
              value: {
                if (root.hasBattery) {
                  if (!root.lastSleep) return "—"
                  var s = root.fmtW(root.lastSleep.watts)
                  if (root.lastSleep.cxsd_pct !== null && root.lastSleep.cxsd_pct !== undefined) {
                    s += " (" + Commons.I18n.formatNumber(Math.round(root.lastSleep.cxsd_pct)) + "%)"
                  } else if (root.lastSleep.mins) {
                    s += " (" + Commons.I18n.formatNumber(root.lastSleep.mins) + "m)"
                  }
                  return s
                }
                if (root.live.cpu_w !== null || root.live.gpu_w !== null) {
                  return root.fmtW(root.live.cpu_w, 1) + " / " + root.fmtW(root.live.gpu_w, 1)
                }
                if (root.live.brightness_pct !== null) return root.fmtPct(root.live.brightness_pct)
                return root.fmtPct(root.live.gpu_pct)
              }
            }
          }
        }
      }
    }
  }

  component InfoPair: Row {
    property string label: ""
    property string value: ""

    width: parent.width
    spacing: Style.space(8)

    InfoLabel { text: label }
    Item { width: Math.max(0, parent.width - parent.children[0].implicitWidth - parent.children[2].implicitWidth - parent.spacing * 2); height: 1 }
    InfoValue { text: value }
  }

  component InfoLabel: Text {
    textFormat: Text.PlainText
    color: root.fg
    opacity: 0.6
    font.family: root.fontFamily
    font.pixelSize: Style.font.bodySmall
  }

  component InfoValue: Text {
    textFormat: Text.PlainText
    color: root.fg
    font.family: root.fontFamily
    font.pixelSize: Style.font.bodySmall
  }
}
