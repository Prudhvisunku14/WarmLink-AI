## What changed and why

## How it was checked
- [ ] Unit tests (`py -3.12 -X utf8 -B -m unittest discover -s tests -t .`)
- [ ] Browser check for the screens touched (one tool at a time)
- [ ] Skipped tests are reported as skipped

## Safety
- [ ] No databases, `demo/`, credentials, `.env`, keys or road-network downloads are included
- [ ] Simulated, estimated and real data remain clearly labelled
- [ ] Permissions and ownership checks are unchanged or tested
