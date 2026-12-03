# eztrace: trace-directory divergence

The unchanged source test `test/mpi/test_mpi_waitall.sh` launches `mpirun.mpich -np 4` and reads a fixed `waitall_trace/eztrace_log.otf2` output path. In the official log, four processes announce `dir: waitall_trace` (lines 3871–3877) and later emit invalid OTF2 archive-handle errors, but no trace-directory-exists error at that point.

In the [five-attempt replay](https://github.com/MegaFlowAI/BuildBench-Reproduction/actions/runs/46871738081), the first build likewise announces `dir: waitall_trace` (lines 3399–3405), then OTF2 reports `Could not create archive trace directory!` and `Couldn't create directories on root.` (lines 3406–3410). Invalid archive-handle errors also occur later, beginning around line 5270. All five attempts retain missing or extra diagnostics under the full comparison.

The fixed path and concurrent MPI startup make a directory-creation race plausible. The logs alone do not prove whether the difference is process scheduling, filesystem behavior, or OTF2 state; it is not established as an ISA effect. The extra error cannot be discarded when claiming a strict reproduction.
