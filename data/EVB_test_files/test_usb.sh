#!/bin/bash
date

if [ $# -ne 1 ]; then
	echo "Please enter the number of USB flash drives"
	echo "QA_FAIL_USB"
	exit 1
else
	usb_num=$1
fi

# 在任何卸载或格式化之前，先核对候选设备类型和数量。
all_disk=()
while IFS= read -r candidate; do
	remove_flag=$(cat "/sys/block/$candidate/removable") || continue
	[[ "$remove_flag" == "1" ]] && all_disk+=("$candidate")
done < <(ls /dev/ | grep '^sd[a-f]$')
if [[ "${#all_disk[@]}" != "$usb_num" ]]; then
	echo "Unexpected device count: ${#all_disk[@]}, expected $usb_num"
	echo "QA_FAIL_USB"
	exit 1
fi

usb_cnt=0
for device in "${all_disk[@]}"
do
	echo "Current device: $device"
	usb_addr=/dev/$device
	mapfile -t all_part < <(fdisk -l "$usb_addr" | awk -v disk="$usb_addr" 'index($1, disk) == 1 && substr($1, length(disk)+1) ~ /^p?[0-9]+$/ {print $1}')
	for partition in "${all_part[@]}"
	do
		sudo umount -f "$partition"
	done

	sudo umount -f $usb_addr

	sudo mkfs.ext4 -F $usb_addr
	if [ $? -ne 0 ];then
		echo "Failed to format USB flash drive"
		echo "QA_FAIL_USB"
		exit 1
	fi

	echo "n
	p
	1


	w
	" | fdisk $usb_addr && sudo mkfs.ext4 -F ${usb_addr}1
	if [ $? -ne 0 ];then
		echo "USB flash drive partition failed"
		echo "QA_FAIL_USB"
		exit 1
	fi

	part_addr=${usb_addr}1
	mnt_addr=/media/USBtest
	mkdir -p $mnt_addr
	sudo mount -t ext4 $part_addr $mnt_addr
	if [ $? -ne 0 ];then
		echo "Failed to mount USB flash drive"
		echo "QA_FAIL_USB"
		exit 1
	fi

	cp data.bin $mnt_addr
	sync

	diff data.bin $mnt_addr/data.bin
	if [ $? -ne 0 ]; then
		echo "Failed to copy file to USB flash drive"
		echo "QA_FAIL_USB"
		exit 1
	fi

	rm -rf $mnt_addr/data.bin
	if [ $? -ne 0 ]; then
		echo "Failed to delete files from USB flash drive"
		echo "QA_FAIL_USB"
		exit 1
	fi
	sync

	sudo umount -f $part_addr
	if [ $? -ne 0 ]; then
		echo "Failed to umount USB flash drive"
		echo "QA_FAIL_USB"
		exit 1
	fi

	rm -rf $mnt_addr

	let usb_cnt+=1
done

if [ $usb_cnt -ne $usb_num ];then
	echo "The number of USB flash drives is not $usb_num"
	echo "QA_FAIL_USB"
	exit 1
fi

date
echo "QA_PASS_USB"
