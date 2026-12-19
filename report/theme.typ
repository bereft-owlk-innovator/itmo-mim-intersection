#let ink = rgb("#142e44")
#let accent = rgb("#006e68")
#let muted = rgb("#476174")
#let tint = rgb("#e2f2ed")
#let hot = rgb("#ab4427")
#let tab(cols, heads, rows, size: 10pt, pad: 5pt, hilite: -1, lefts: (0,)) = {
  set text(size: size)
  set par(leading: 0.48em)
  table(columns: cols, stroke: none, inset: (x: pad, y: pad),
    align: (x,y)=> if lefts.contains(x) {left+horizon} else {right+horizon},
    fill: (x,y)=> if y==0 {ink} else if y==hilite {tint} else if calc.even(y) {rgb("#eff4f7")} else {white},
    table.header(..heads.map(x=>text(fill:white,weight:"bold",x))),
    ..rows.flatten().map(x=>if type(x)==str {text(x)} else {x}))
}
#let caption(body) = block(above: 4pt, below: 9pt, text(size:9pt,fill:muted,body))
#let lead(body) = block(above: 7pt, below: 12pt, text(size:14pt,fill:accent,weight:"bold",body))
#let sub(body) = block(above: 16pt,below: 7pt, text(size:14pt,weight:"bold",body))
#let section(n, title) = {
  if n!="01" { pagebreak() }
  block(below: 12pt, text(size:23pt,weight:"bold")[#text(fill:accent)[#n] #h(6pt)#title])
}
