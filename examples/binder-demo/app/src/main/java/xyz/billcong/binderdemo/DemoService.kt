package xyz.billcong.binderdemo

import android.app.Service
import android.content.Intent
import android.os.Binder
import android.os.IBinder
import android.os.Process
import android.os.SystemClock
import android.os.Trace
import android.util.Log

const val TAG = "BinderDemo"

/** Logs one line with the process, the thread and the method being run. */
fun logCall(side: String, method: String) {
    Log.i(TAG, "$side pid=${Process.myPid()} thread=${Thread.currentThread().name} $method")
}

/** Runs [block] inside a named slice, so it shows up in a Perfetto trace. */
inline fun <T> traced(name: String, block: () -> T): T {
    Trace.beginSection(name)
    try {
        return block()
    } finally {
        Trace.endSection()
    }
}

class DemoService : Service() {
    private val binder = object : IDemoService.Stub() {
        override fun getPid(): Int = handle("getPid") { Process.myPid() }

        override fun add(a: Int, b: Int): Int = handle("add") { a + b }

        override fun fireAndForget(seq: Int) = handle("fireAndForget#$seq") {
            SystemClock.sleep(500) // stand-in for slow work
            logCall("server", "fireAndForget#$seq done")
        }

        override fun sendBytes(data: ByteArray): Int = handle("sendBytes") { data.size }

        override fun killSelf() = handle("killSelf") { Process.killProcess(Process.myPid()) }
    }

    override fun onBind(intent: Intent): IBinder = binder

    private inline fun <T> handle(method: String, block: () -> T): T = traced("server:$method") {
        logCall("server", "$method callingPid=${Binder.getCallingPid()}")
        block()
    }
}
