#let payload = json(bytes(sys.inputs.payload))
#set page(width: 1080pt, height: 1920pt, fill: rgb("#0B1020"), margin: 0pt)
#set text(font: "Handjet", lang: "ar", dir: rtl, fill: white)
#align(center + horizon)[
  #payload.text
]
