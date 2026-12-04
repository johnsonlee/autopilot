import ctypes
from unittest import mock

from .support import Case, Result
from autopilot import console_stats as stats


class MetersTest(Case):
    def setUp(self):
        super().setUp()
        self.m = stats.SystemStatus(self.root, self.runner)

    def test_linux_counters_and_shared_cache(self):
        self.m.system = "Linux"
        data = {"/proc/stat":"cpu 20 0 10 80 0\ncpu0 10 0 10 80 0 0 0 0 4 0\ncpu2 10 0 0 0 0", "/proc/net/dev":"en0: 100 0 0 0 0 0 0 0 200",
                "/proc/meminfo":"MemAvailable: 60 kB\nMemTotal: 100 kB"}
        self.m.read = data.__getitem__
        with mock.patch("time.monotonic", side_effect=[2,2.4,4,6,1]):
            first = self.m.snapshot()
            self.assertEqual(first["cpu"]["state"], "pending")
            self.assertEqual(first["memory"], {"total":102400, "used":40960})
            self.assertIs(self.m.snapshot(), first)
            data.update({"/proc/stat":"cpu0 20 0 20 100 0 0 0 0 15 0\ncpu2 20 0 0 0 0","/proc/net/dev":"en0: 160 0 0 0 0 0 0 0 220"})
            sample = self.m.snapshot()
            self.assertEqual([(c["id"],c["percent"]) for c in sample["cpu"]["cores"]], [(0,50),(2,100)])
            self.assertEqual(sample["network"], {"state":"ready","down":30,"up":10})
            data["/proc/stat"] += "\ncpu4 1 2 3 4 5"
            data["/proc/net/dev"] = "en1: 9999 0 0 0 0 0 0 0 9999"
            sample = self.m.snapshot()
            self.assertEqual(sample["network"]["state"], "pending")
            self.assertTrue(all(c["state"] == "pending" for c in sample["cpu"]["cores"]))
            self.assertEqual(self.m.snapshot()["network"]["state"], "pending")
        self.assertIsNone(stats.network_delta({"x":(2,5)}, {"x":(3,1)}, 1))
        self.assertIsNone(stats.cpu_delta((3,5),(2,8),1))
        self.assertIsNone(stats.cpu_delta((3,5),(3,5),1))
        data["/proc/stat"] = "broken"
        self.assertIsNone(stats.available(self.m.ticks))
        self.m.read = mock.Mock(side_effect=OSError)
        self.assertIsNone(stats.available(self.m.memory))
        self.assertIsNone(stats.available(self.m.interfaces))

    def test_darwin_and_unavailable(self):
        self.m.system = "Darwin"
        self.runner.on(["netstat"], Result(0,"en0 1500 <Link#1> value 10 0 420 20 0 560 0"))
        self.runner.on(["sysctl"], Result(0,"65536"))
        self.runner.on(["vm_stat"], Result(0,"page size of 4096 bytes\nPages free: 2.\nPages inactive: 3.\nPages speculative: 1."))
        self.assertEqual(self.m.interfaces(), {"en0":(420,560)})
        self.assertEqual(self.m.memory(), {"total":65536,"used":40960})
        self.runner.on(["sysctl"], Result(0,"1"))
        self.assertIsNone(self.m.memory())
        self.runner.on(["netstat"], Result(1))
        self.assertIsNone(stats.available(self.m.interfaces))
        with mock.patch.object(stats,"mach_ticks", return_value={0:(1,2,3,4)}):
            self.assertEqual(self.m.ticks(), {0:(1,2,3,4)})
        self.m.system = "Other"
        self.assertIsNone(self.m.ticks())
        self.assertIsNone(self.m.memory())
        self.assertIsNone(self.m.interfaces())
        with mock.patch("shutil.disk_usage", return_value=(0,0,0)):
            self.assertIsNone(self.m.disk())
        with mock.patch("shutil.disk_usage", return_value=(100,60,30)):
            self.assertEqual(self.m.disk(), {"total":100,"used":60,"free":30})
        self.m.path = self.root/"missing"
        self.assertIsNone(self.m.snapshot()["disk"])

    def test_mach_ticks_release_host_port(self):
        lib = mock.Mock()
        word = ctypes.c_uint32
        values = (word * 8)(2,4,8,16,3,5,7,11)
        def fill(host, flavor, cores, data, length):
            ctypes.cast(cores, ctypes.POINTER(word))[0] = 2
            ctypes.cast(length, ctypes.POINTER(word))[0] = 8
            ctypes.cast(data, ctypes.POINTER(ctypes.POINTER(word)))[0] = ctypes.cast(values,ctypes.POINTER(word))
            return 0
        with mock.patch.object(ctypes, "CDLL", return_value=lib), \
                mock.patch.object(ctypes, "c_uint") as port:
            port.in_dll.return_value = word(7)
            lib.host_processor_info.side_effect = fill
            self.assertEqual(stats.mach_ticks(), {0:(2,4,16,8),1:(3,5,11,7)})
            lib.vm_deallocate.assert_called_once()
            self.assertEqual(lib.vm_deallocate.call_args.args[2].value,32)
            lib.host_processor_info.side_effect = None
            lib.host_processor_info.return_value = 1
            self.assertIsNone(stats.available(stats.mach_ticks))
            self.assertEqual(lib.mach_port_deallocate.call_count,2)
