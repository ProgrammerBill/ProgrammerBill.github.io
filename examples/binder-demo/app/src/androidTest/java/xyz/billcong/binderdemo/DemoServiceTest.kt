package xyz.billcong.binderdemo

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.DeadObjectException
import android.os.IBinder
import android.os.Process
import android.os.SystemClock
import android.os.TransactionTooLargeException
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.util.concurrent.CountDownLatch
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class DemoServiceTest {
    private val context: Context = InstrumentationRegistry.getInstrumentation().targetContext
    private val binders = LinkedBlockingQueue<IBinder>()
    private val connection = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName, service: IBinder) = binders.put(service)
        override fun onServiceDisconnected(name: ComponentName) = Unit
    }
    private lateinit var service: IDemoService

    @Before
    fun bind() {
        val intent = Intent(context, DemoService::class.java)
        assertTrue(context.bindService(intent, connection, Context.BIND_AUTO_CREATE))
        // Restarting after killSelf() is delayed by the system, so wait generously.
        val binder = binders.poll(20, TimeUnit.SECONDS) ?: error("service did not connect")
        service = IDemoService.Stub.asInterface(binder)
    }

    @After
    fun unbind() = context.unbindService(connection)

    @Test
    fun service_runs_in_another_process() {
        assertNotEquals(Process.myPid(), service.pid)
    }

    @Test
    fun add_returns_sum() {
        assertEquals(5, service.add(2, 3))
    }

    @Test
    fun oneway_returns_before_work_finishes() {
        val start = SystemClock.elapsedRealtime()
        service.fireAndForget(1) // the service works for 500 ms
        val elapsed = SystemClock.elapsedRealtime() - start
        assertTrue("took $elapsed ms", elapsed < 200)
    }

    @Test
    fun large_payload_throws() {
        assertEquals(1024, service.sendBytes(ByteArray(1024)))
        assertThrows(TransactionTooLargeException::class.java) {
            service.sendBytes(ByteArray(2 * 1024 * 1024))
        }
    }

    @Test
    fun call_after_kill_throws() {
        val died = CountDownLatch(1)
        service.asBinder().linkToDeath({ died.countDown() }, 0)
        service.killSelf()
        assertTrue(died.await(5, TimeUnit.SECONDS))
        assertThrows(DeadObjectException::class.java) { service.add(1, 1) }
    }
}
