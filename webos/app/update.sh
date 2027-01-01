#!/bin/sh
# bin/kinora-update: pide a Homebrew Channel que instale una versión nueva de Kinora. Lo abre el navegador (native
# messaging) cuando update.js ya comprobó la firma de la ficha. Recibe 4 bytes con el largo y {"k":"<sha256><versión>"},
# siempre de 84 bytes. La dirección se arma aquí: nadie puede pedir otro archivo, y Homebrew Channel comprueba el sha256.
T=${CN_RUN_DIR:-/tmp/co.com.kinora.tv}
[ -d "$T" ] && [ -w "$T" ] || T=/tmp
answer() { printf '\010\000\000\000{"ok":%s}' "$1"; exit 0; }

M=$(dd bs=1 count=88 2>/dev/null | tr -cd '0-9a-zA-Z._"{}:')
case "$M" in *'{"k":"'*'"}') ;; *) answer 0 ;; esac
M=${M#*'{"k":"'}; M=${M%'"}'}
V=${M#????????????????????????????????????????????????????????????????}; H=${M%"$V"}; V=${V%%_*}
case "$H" in *[!0-9a-f]*) answer 0 ;; esac
case "$V" in *[!0-9.]*|*.*.*.*|.*|*.|*..*) answer 0 ;; *.*.*) ;; *) answer 0 ;; esac
[ ${#H} = 64 ] || answer 0

R=$T/kinora-update.log
rm -f "$R"
# Queda en marcha al responder: la descarga son más de 100 MB. Con la entrada cerrada, luna-send-pub terminaría.
( sleep 900 | luna-send-pub -i luna://org.webosbrew.hbchannel.service/install \
	"{\"ipkUrl\":\"https://app.kinora.com.co/Kinora-LG-$V.ipk\",\"ipkHash\":\"$H\",\"subscribe\":true}" ) </dev/null >"$R" 2>&1 &
n=0
while [ $n -lt 15 ]; do
	sleep 1; n=$((n + 1))
	grep -q '"returnValue" *: *false' "$R" 2>/dev/null && answer 0
	grep -q '"statusText"' "$R" 2>/dev/null && answer 1
done
answer 0
