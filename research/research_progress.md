# Progress

| Phase | State |
| --- | --- |
| 1 Audit | Done |
| 2 Retrieval and truncation | Fixed, 17 tests pass |
| 3 Localization benchmark | Done |
| 4 Adaptive context | Outlines, wider ranges and a fuller `find` implemented; effect on calls not measured. Hiding already displayed code was not done: history compaction may have removed it from the context |
| 5 Workflow | E5 run, no gain; routing rejected on saved outcomes |
| 6 Verification and recovery | Comparison with the original source, best-state `restore` and hints for rejected edits implemented and tested. A static patch check was added after the runs |
| 7 Controlled experiments | E5, E10 and E11 run on 17 December: no improvement, and a fault in their edit instructions |
| 8 Research | Six designs: two tested and rejected, one deferred, one implemented and measured offline, two designed |
| 9 Deliverables | Updated with the results |

`agent/` is now E12: E10 with the edit format repaired, the skill read again and the static patch check. It has not been run with a model.
