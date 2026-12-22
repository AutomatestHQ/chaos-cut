#let payload = json(bytes(sys.inputs.payload))
#set page(width: 1920pt, height: 1080pt, fill: rgb("#0B1020"), margin: 48pt)
#set text(font: "Handjet", lang: "ar", dir: rtl, fill: white)
#align(center + horizon)[
  #payload.text
  #box(dir: ltr)[#payload.at("code", default: "")]
]
