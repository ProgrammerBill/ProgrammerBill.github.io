---
layout:     post
title:      "Android P编译简析[一]"
summary:    '"build system"'
date:       2019-04-01 17:44:00
author:     "Bill"
header-img: "img/bill/header-posts/2019-01-17.jpg"
catalog: true
tags:
    - android
    - build
---



<!-- vim-markdown-toc GFM -->

* [0.前言大纲](#0前言大纲)
* [1. Makefile编译时序图:](#1-makefile编译时序图)

<!-- vim-markdown-toc -->

# 0.前言大纲

![](/img/bill/in-posts/2019-04-01/1.png)

大图链接:

[https://www.billcong.xyz/img/bill/in-posts/2019-04-01/1.png](https://www.billcong.xyz/img/bill/in-posts/2019-04-01/1.png)


# 1. Makefile编译时序图:

下图是Android P编译时涉及的关键Makefile

![](/img/bill/in-posts/2019-04-01/2.png)

大图链接:

[https://www.billcong.xyz/img/bill/in-posts/2019-04-01/2.png](https://www.billcong.xyz/img/bill/in-posts/2019-04-01/2.png)

