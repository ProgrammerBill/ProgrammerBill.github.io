package xyz.billcong.binderdemo;

interface IDemoService {
    int getPid();
    int add(int a, int b);
    oneway void fireAndForget(int seq);
    /** Returns the number of bytes received. */
    int sendBytes(in byte[] data);
    /** Kills the service process, to show what the client sees. */
    oneway void killSelf();
}
