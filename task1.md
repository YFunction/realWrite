新的任务:

现在你需要将你的笔与机械臂同步，你的机械臂是DexArm，你可以通过串口通信来和你的机械臂交互。具体的，你可以参考如下网址：
https://manual.rotrics.com/v1.0-chinese/api_and_sdk_chn/ji-xie-bi-kong-zhi-xie-yi
https://github.com/Rotrics-Dev/DexArm_API
https://github.com/Rotrics-Dev/DexArm_API/blob/master/README_CN.md
请优先选择比较成熟的方案，可以整合。

具体要求为：
借助上文的基础，实现：
1. 打开软件后第一步是连接机械臂，这里输入名称之后连接
2. 第二步强制性要求调整工作高度，这里采取的方法是z=工作高度+GCode中的z高度。需要有几个按钮来设置步长，以及z轴的上下运动和设置当前高度为工作高度
3. 和上面程序一样，需要有书写区域，以及调整缩放比例和原点的设置
4. 有home按钮，有紧急停止按钮
5. 数位板书写汉字时，需要及时的将信息发送到机械臂端，而不是等待书写玩一个笔画之后在进行发送
6. 其他的可能的功能，以及完善