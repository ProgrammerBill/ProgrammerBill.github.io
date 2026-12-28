package xyz.billcong.binderdemo

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.content.ServiceConnection
import android.os.Bundle
import android.os.IBinder
import android.os.SystemClock
import android.util.Log
import android.view.View
import android.widget.Button
import android.widget.TextView
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class MainActivity : Activity() {
    // Synchronous Binder calls block their thread, so keep them off the main thread.
    private val client = Executors.newSingleThreadExecutor { Thread(it, "demo-client") }
    private lateinit var output: TextView
    private var seq = 0

    @Volatile
    private var service: IDemoService? = null

    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, binder: IBinder) {
            service = IDemoService.Stub.asInterface(binder)
            show(getString(R.string.connected))
        }

        override fun onServiceDisconnected(name: ComponentName) {
            service = null
            show(getString(R.string.disconnected))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_main)
        output = findViewById(R.id.output)

        onClick(R.id.add) { "add(2, 3) = ${it.add(2, 3)}, server pid = ${it.pid}" }
        onClick(R.id.oneway) {
            it.fireAndForget(++seq)
            "fireAndForget#$seq returned"
        }
        onClick(R.id.large) { "sendBytes = ${it.sendBytes(ByteArray(2 * 1024 * 1024))}" }
        onClick(R.id.kill) {
            val died = CountDownLatch(1)
            it.asBinder().linkToDeath({ died.countDown() }, 0)
            it.killSelf()
            died.await(5, TimeUnit.SECONDS)
            "add(1, 1) = ${it.add(1, 1)}" // expected to throw: this reference is dead for good
        }
        bindService(Intent(this, DemoService::class.java), connection, BIND_AUTO_CREATE)
    }

    override fun onDestroy() {
        unbindService(connection)
        client.shutdown()
        super.onDestroy()
    }

    /** Runs [call] on the client thread and shows its result, or the exception, with the time taken. */
    private fun onClick(id: Int, call: (IDemoService) -> String) {
        findViewById<Button>(id).setOnClickListener { view: View ->
            val name = resources.getResourceEntryName(view.id)
            client.execute {
                val target = service ?: return@execute show(getString(R.string.disconnected))
                logCall("client", "$name start")
                val start = SystemClock.elapsedRealtime()
                val result = try {
                    traced("client:$name") { call(target) }
                } catch (e: Exception) {
                    Log.w(TAG, "client $name failed", e)
                    e.toString()
                }
                val elapsed = SystemClock.elapsedRealtime() - start
                logCall("client", "$name end")
                show("$result\n($elapsed ms)")
            }
        }
    }

    private fun show(text: String) = runOnUiThread { output.append("$text\n\n") }
}
