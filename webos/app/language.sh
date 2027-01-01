	# Kinora: el paquete solo trae la interfaz de Chromium en inglés, y la página elegiría inglés. Se le da el idioma
	# del televisor; si no lo dice, el de su país, y si tampoco se sabe, español. Lo elegido dentro de Kinora manda.
	KQ=$T/kinora-lang.reply KL=
	rm -f "$KQ"; true 2>/dev/null > "$KQ"
	( luna_ask luna://com.webos.service.settings/getSystemSettings '{"keys":["localeInfo"]}' "$KQ"
	  json_of "$KQ" UI; line1 "$S/kinora-lang"
	  case "$V" in [a-z][a-z]-*) [ "$L1" = "$V" ] || echo "$V" > "$S/kinora-lang" ;; esac ) </dev/null >/dev/null 2>&1 &
	line1 "$S/kinora-lang"; KL=$L1
	if [ -z "$KL" ]; then	# solo el primer arranque espera la respuesta (2 s como mucho)
		n=0 st=0.1; sleep $st 2>/dev/null || st=1
		while [ $n -lt 20 ] && ! grep -q '"returnValue"' "$KQ" 2>/dev/null; do
			sleep $st; n=$((n + 1)); [ "$st" = 1 ] && n=$((n + 9))
		done
		json_of "$KQ" UI; KL=$V
	fi
	case "$KL" in
	[a-z][a-z]-*) KL=${KL%%-*} ;;
	*)	KL=es
		case "$CC_FROM" in "the TV gives no country"*) ;; *) case "$CC" in
			US|GB|IE|CA|AU|NZ|ZA) KL=en ;; BR|PT|AO|MZ) KL=pt ;; FR|BE|LU) KL=fr ;; DE|AT|CH) KL=de ;; IT) KL=it ;;
			RU|BY|KZ) KL=ru ;; TR) KL=tr ;; JP) KL=ja ;; KR) KL=ko ;; CN|TW|HK) KL=zh ;; ID) KL=id ;; VN) KL=vi ;; IN) KL=hi ;;
			SA|AE|EG|MA|DZ|TN|JO|IQ|KW|QA) KL=ar ;;
		esac ;; esac ;;
	esac
	KLANGS=$KL,en; [ "$KL" = en ] && KLANGS=en,es
	EXTRA="$EXTRA--accept-lang=$KLANGS "
	echo "$KLANGS" > "$T/kinora-lang.txt"
