#!/bin/bash
# Auto-resume script: checks every hour, if errors exist and 24h passed - restarts
cd /Users/capeducation/darsmaster

while true; do
    # Check if audit is running
    if pgrep -f "april_full_audit.py" > /dev/null; then
        echo "$(date): Audit is running, sleeping 1h"
        sleep 3600
        continue
    fi
    
    # Check if there are errors to retry
    ERROR_COUNT=$(python3 -c "
import json
with open('output/april_audit/results.json') as f:
    r = json.load(f)
errors = [x for x in r if x.get('error')]
print(len(errors))
" 2>/dev/null)
    
    TOTAL=$(python3 -c "
import json
with open('output/april_audit/results.json') as f:
    r = json.load(f)
print(len(r))
" 2>/dev/null)
    
    if [ "$ERROR_COUNT" -gt "0" ] 2>/dev/null; then
        echo "$(date): Found $ERROR_COUNT errors out of $TOTAL. Removing errors and restarting..."
        
        # Remove errors from results
        python3 -c "
import json
with open('output/april_audit/results.json') as f:
    r = json.load(f)
ok = [x for x in r if not x.get('error')]
with open('output/april_audit/results.json', 'w', encoding='utf-8') as f:
    json.dump(ok, f, ensure_ascii=False, indent=2, default=str)
print(f'Kept {len(ok)}, removed {len(r)-len(ok)} errors')
"
        # Restart audit
        rm -f STOP
        nohup python3 -u april_full_audit.py > output/april_audit/nohup_auto.log 2>&1 &
        echo "$(date): Restarted with PID $!"
        
        # Wait for it to finish (check every 10 min)
        while pgrep -f "april_full_audit.py" > /dev/null; do
            sleep 600
        done
        
        echo "$(date): Audit finished, will check again in 24h for errors"
        sleep 86400
    else
        echo "$(date): No errors or all done. Total: $TOTAL results."
        # Check if all 585 are done
        if [ "$TOTAL" -ge "585" ] 2>/dev/null; then
            echo "$(date): ALL DONE! Exiting."
            break
        fi
        sleep 86400
    fi
done
