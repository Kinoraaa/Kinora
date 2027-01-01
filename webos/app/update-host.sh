	# Kinora: el programa con el que la extensión pide instalar una versión nueva (bin/kinora-update).
	KUJ="{\"name\": \"co.com.kinora.update\", \"description\": \"Kinora: actualizaciones\", \"path\": \"$D/bin/kinora-update\", \"type\": \"stdio\", \"allowed_origins\": [\"chrome-extension://$TVT/\"]}"
	line1 "$NMH/co.com.kinora.update.json"
	[ "$L1" = "$KUJ" ] || echo "$KUJ" 2>/dev/null > "$NMH/co.com.kinora.update.json"
